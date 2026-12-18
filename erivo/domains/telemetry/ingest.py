from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import orjson

from erivo.domains.ingest.buffer import Entry
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    ProfileRecord,
    ReplaySegment,
    Session,
    SessionAggregate,
    Transaction,
    UserReport,
)

TelemetryRecord = (
    Transaction
    | LogRecord
    | CheckIn
    | UserReport
    | Session
    | SessionAggregate
    | ReplaySegment
    | ProfileRecord
)

SESSION_AGGREGATE_STATUSES = ("exited", "errored", "abnormal", "unhandled", "crashed")


def parse_session_aggregates(entry: Entry, scrubber: Scrubber) -> list[SessionAggregate]:
    data = _dict(orjson.loads(entry.payload))
    groups = data.get("aggregates")
    attrs = _dict(data.get("attrs"))
    release = attrs.get("release")
    if not isinstance(groups, list) or not isinstance(release, str) or not release:
        raise ValueError("Invalid session aggregates")
    if "\0" in release:
        raise ValueError("Invalid session aggregate release")

    environment = attrs.get("environment")
    if not isinstance(environment, str) or "\0" in environment:
        environment = None
    attrs = scrubber.scrub({"release": release, "environment": environment})
    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    buckets: dict[datetime, dict[str, int]] = {}
    valid_group = False
    for group in cast(list[object], groups):
        parsed = _session_aggregate_group(_dict(group))
        if parsed is None:
            continue
        minute, counts = parsed
        valid_group = True
        if any(counts.values()):
            bucket = buckets.setdefault(minute, dict.fromkeys(SESSION_AGGREGATE_STATUSES, 0))
            for status, count in counts.items():
                bucket[status] += count

    if groups and not valid_group:
        raise ValueError("No valid session aggregate groups")
    return [
        SessionAggregate(
            project_id=entry.project_id,
            release=attrs["release"][:512],
            environment=_optional_str(attrs["environment"]),
            started_at=minute,
            received_at=received,
            **counts,
        )
        for minute, counts in buckets.items()
    ]


def _session_aggregate_group(group: dict[str, Any]) -> tuple[datetime, dict[str, int]] | None:
    started = group.get("started")
    if not isinstance(started, str):
        return None
    try:
        started_at = datetime.fromisoformat(started)
        if started_at.tzinfo is None:
            return None
        minute = started_at.astimezone(UTC).replace(second=0, microsecond=0)
    except (ValueError, OverflowError):
        return None

    counts = {status: group.get(status, 0) for status in SESSION_AGGREGATE_STATUSES}
    if any(type(count) is not int or not 0 <= count < 2**32 for count in counts.values()):
        return None
    return minute, counts


def parse_telemetry(entry: Entry, scrubber: Scrubber) -> TelemetryRecord | None:
    try:
        raw = orjson.loads(entry.payload)
    except (orjson.JSONDecodeError, TypeError):
        return None
    if not isinstance(raw, dict):
        raw = {"events": raw}
    data = cast(dict[str, Any], scrubber.scrub(raw))
    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    event_id = _uuid(entry.event_id) or uuid4()

    if entry.type == "transaction":
        return _transaction(entry, data, received, event_id)
    if entry.type == "log":
        return _log(entry, data, received)
    if entry.type == "check_in":
        return _check_in(entry, data, received)
    if entry.type == "user_report":
        return _user_report(entry, data, received, event_id)
    if entry.type == "session":
        return _session(entry, data, received)
    if entry.type in ("replay_event", "replay_recording"):
        return _replay(entry, data, received)
    if entry.type in ("profile", "profile_chunk"):
        return _profile(entry, data, received)
    return None


def _transaction(
    entry: Entry,
    data: dict[str, Any],
    received: datetime,
    event_id: UUID,
) -> Transaction:
    trace = _dict(_dict(data.get("contexts")).get("trace"))
    started = _time(data.get("start_timestamp"), received)
    finished = _time(data.get("timestamp"), received)
    duration = max(0, int((finished - started).total_seconds() * 1000))
    return Transaction(
        id=event_id,
        project_id=entry.project_id,
        trace_id=_uuid(trace.get("trace_id")),
        span_id=_span(trace.get("span_id")),
        parent_span_id=_span(trace.get("parent_span_id")),
        name=str(data.get("transaction") or data.get("message") or "unknown")[:512],
        op=_optional_str(trace.get("op")),
        status=_optional_str(data.get("status") or trace.get("status")),
        started_at=started,
        finished_at=finished,
        duration_ms=duration,
        platform=_optional_str(data.get("platform")),
        release=_optional_str(data.get("release")),
        environment=_optional_str(data.get("environment")),
        tags=_tags(data.get("tags")),
        measurements=_dict(data.get("measurements")),
        spans=list(data.get("spans") or []),
        payload=data,
        received_at=received,
    )


def parse_logs(entry: Entry, scrubber: Scrubber) -> list[LogRecord]:
    try:
        raw = orjson.loads(entry.payload)
    except (orjson.JSONDecodeError, TypeError):
        return []
    if isinstance(raw, dict) and "items" in raw:
        if raw.get("version") not in (None, 1, 2):
            return []
        raw = raw["items"]
        if not isinstance(raw, list):
            return []
    items = raw if isinstance(raw, list) else [raw]
    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    logs = []
    for item in items:
        if isinstance(item, dict):
            record = _log(entry, scrubber.scrub(item), received)
            if record is not None:
                logs.append(record)
    return logs


def _log(entry: Entry, data: dict[str, Any], received: datetime) -> LogRecord | None:
    body = data.get("body")
    if not isinstance(body, str):
        body = data.get("message")
        if not isinstance(body, str):
            return None
    attrs = _dict(data.get("attributes"))
    metadata = _dict(data.get("metadata"))
    return LogRecord(
        id=uuid4(),
        project_id=entry.project_id,
        timestamp=_time(data.get("timestamp"), received),
        level=str(data.get("level") or _log_attr(attrs, "sentry.severity_text") or "info")[:16],
        body=body[:8192],
        trace_id=(
            _uuid(data.get("trace_id"))
            or _uuid(metadata.get("trace_id"))
            or _uuid(_log_attr(attrs, "sentry.trace_id"))
        ),
        span_id=(
            _span(
                data.get("span_id") or metadata.get("span_id") or _log_attr(attrs, "sentry.span_id")
            )
            or _span(_log_attr(attrs, "sentry.trace.parent_span_id"))
        ),
        attributes=attrs,
        payload=data,
        received_at=received,
    )


def _log_attr(attrs: dict[str, Any], key: str) -> str | None:
    attr = attrs.get(key)
    value = attr.get("value") if isinstance(attr, dict) else attr
    return value if isinstance(value, str) else None


def _check_in(entry: Entry, data: dict[str, Any], received: datetime) -> CheckIn:
    return CheckIn(
        id=_uuid(data.get("check_in_id")) or uuid4(),
        project_id=entry.project_id,
        monitor_slug=str(data.get("monitor_slug") or "unknown")[:128],
        status=str(data.get("status") or "unknown")[:16],
        duration_ms=_duration_ms(data.get("duration")),
        timestamp=_time(data.get("timestamp"), received),
        payload=data,
        received_at=received,
    )


def _user_report(
    entry: Entry,
    data: dict[str, Any],
    received: datetime,
    event_id: UUID,
) -> UserReport:
    return UserReport(
        id=_uuid(data.get("id")) or event_id,
        project_id=entry.project_id,
        event_id=_uuid(data.get("event_id")),
        name=_optional_str(data.get("name")),
        email=_optional_str(data.get("email")),
        comments=str(data.get("comments") or "")[:8192],
        timestamp=_time(data.get("timestamp"), received),
        payload=data,
        received_at=received,
    )


def _replay(
    entry: Entry,
    data: dict[str, Any],
    received: datetime,
) -> ReplaySegment | None:
    replay_id = _uuid(data.get("replay_id")) or _uuid(data.get("event_id")) or _uuid(entry.event_id)
    if replay_id is None:
        return None
    segment_id = _int(data.get("segment_id")) or _int(data.get("segment")) or 0
    return ReplaySegment(
        project_id=entry.project_id,
        replay_id=replay_id,
        segment_id=segment_id,
        kind="event" if entry.type == "replay_event" else "recording",
        timestamp=_time(data.get("timestamp"), received),
        payload=data,
        received_at=received,
    )


def _profile(
    entry: Entry,
    data: dict[str, Any],
    received: datetime,
) -> ProfileRecord:
    return ProfileRecord(
        id=_uuid(entry.event_id) or uuid4(),
        project_id=entry.project_id,
        transaction_id=_uuid(data.get("transaction_id")),
        timestamp=_time(data.get("timestamp"), received),
        platform=_optional_str(data.get("platform")),
        release=_optional_str(data.get("release")),
        environment=_optional_str(data.get("environment")),
        payload=data,
        received_at=received,
    )


def _session(entry: Entry, data: dict[str, Any], received: datetime) -> Session | None:
    sid = data.get("sid")
    if not isinstance(sid, str) or not sid or len(sid) > 128:
        return None
    attrs = _dict(data.get("attrs"))
    errors = _int(data.get("errors")) or 0
    return Session(
        project_id=entry.project_id,
        sid=sid,
        did=_optional_str(data.get("did")),
        started_at=_time(data.get("started"), received),
        status=str(data.get("status") or "unknown")[:16],
        errors=errors if 0 <= errors < 2**63 else 0,
        duration_ms=_duration_ms(data.get("duration")),
        release=_optional_str(attrs.get("release", data.get("release"))),
        environment=_optional_str(attrs.get("environment", data.get("environment"))),
        attributes=attrs,
        payload=data,
        received_at=received,
    )


def _is_newer_session(current: Session, incoming: Session) -> bool:
    if current.status in ("exited", "crashed", "abnormal") and incoming.status in ("ok", "unknown"):
        return False
    current_seq = _int(current.payload.get("seq"))
    incoming_seq = _int(incoming.payload.get("seq"))
    if current_seq is not None and incoming_seq is not None:
        return incoming_seq > current_seq
    return _time(incoming.payload.get("timestamp"), incoming.received_at) > _time(
        current.payload.get("timestamp"), current.received_at.replace(tzinfo=UTC)
    )


def merge_session(current: Session, incoming: Session) -> None:
    newer = _is_newer_session(current, incoming)
    payload = incoming.payload if newer else current.payload
    # Carry forward the first explicit start across partial updates, not the receipt fallback.
    fallback = datetime.min
    started = current.payload.get("started")
    if _time(started, fallback) is not fallback:
        payload = payload | {"started": started}
    elif _time(incoming.payload.get("started"), fallback) is not fallback:
        current.started_at = incoming.started_at
        payload = payload | {"started": incoming.payload["started"]}
    current.payload = payload

    if not newer:
        current.did = current.did or incoming.did
        current.release = current.release or incoming.release
        current.environment = current.environment or incoming.environment
        current.attributes = incoming.attributes | current.attributes
        return
    current.status = incoming.status if incoming.status != "unknown" else current.status
    current.errors = max(current.errors, incoming.errors)
    if incoming.duration_ms is not None:
        current.duration_ms = incoming.duration_ms
    if incoming.did is not None:
        current.did = incoming.did
    if incoming.release is not None:
        current.release = incoming.release
    if incoming.environment is not None:
        current.environment = incoming.environment
    current.attributes = current.attributes | incoming.attributes
    current.received_at = incoming.received_at


def _duration_ms(value: Any) -> int | None:
    try:
        millis = float(value) * 1000
    except (TypeError, ValueError, OverflowError):
        return None
    return int(millis) if 0 <= millis < 2**63 else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _optional_str(value: Any) -> str | None:
    return str(value)[:512] if value not in (None, "") else None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _span(value: Any) -> str | None:
    return str(value)[:32] if value else None


def _uuid(value: Any) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value).replace("-", ""))
    except (ValueError, AttributeError):
        return None


def _time(value: Any, fallback: datetime) -> datetime:
    if value is None:
        return fallback
    try:
        if isinstance(value, str):
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            result = datetime.fromtimestamp(float(value), UTC)
        if result.tzinfo is None:
            result = result.replace(tzinfo=UTC)
        return result.astimezone(UTC)
    except (ValueError, TypeError, OverflowError, OSError):
        return fallback


def _tags(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {
            str(item[0]): item[1] for item in value if isinstance(item, list) and len(item) == 2
        }
    return {}


def parse_metrics(entry: Entry, scrubber: Scrubber) -> list[MetricPoint]:
    try:
        payload = orjson.loads(entry.payload)
    except (orjson.JSONDecodeError, TypeError):
        return []
    if not isinstance(payload, dict):
        return []
    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    result: list[MetricPoint] = []
    for item in payload.get("items") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")[:200]
        metric_type = str(item.get("type") or "")
        try:
            value = float(item["value"])
        except (KeyError, TypeError, ValueError):
            continue
        if not name or metric_type not in ("counter", "gauge", "distribution"):
            continue
        result.append(
            MetricPoint(
                project_id=entry.project_id,
                timestamp=_time(item.get("timestamp"), received),
                metric_type=metric_type,
                name=name,
                value=value,
                unit=_optional_str(item.get("unit")),
                trace_id=_uuid(item.get("trace_id")),
                span_id=_span(item.get("span_id")),
                attributes=scrubber.scrub(item.get("attributes") or {}),
                received_at=received,
            )
        )
    return result
