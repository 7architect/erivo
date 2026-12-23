import hashlib
from datetime import UTC, datetime
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import orjson
import zstandard

from erivo.domains.ingest.buffer import Entry
from erivo.domains.performance.repository import STREAMED_TRANSACTION_OPS
from erivo.domains.pipeline.fingerprint import Group, normalize_message
from erivo.domains.pipeline.normalize import Normalized
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.detectors import detect_performance_findings
from erivo.domains.telemetry.models import Transaction

_TITLES = {
    "n_plus_one": "N+1 database queries",
    "slow_sql": "Slow SQL query",
    "slow_http": "Slow HTTP request",
    "large_http_payload": "Large HTTP response payload",
    "render_blocking": "Render-blocking resource",
    "p95_regression": "Transaction p95 regression",
}


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def fingerprint(kind: str, *parts: str | None) -> bytes:
    return hashlib.sha256(orjson.dumps(("erivo.performance", kind, *parts))).digest()


def event_id(project_id: int, *identity: str) -> UUID:
    return uuid5(NAMESPACE_URL, orjson.dumps(("erivo.performance", project_id, *identity)).decode())


def project_scrubber(project: Project) -> Scrubber:
    config = project.settings.get("scrub")
    return Scrubber(cast(dict[str, Any], config) if isinstance(config, dict) else None)


def transaction_events(
    transactions: list[tuple[Transaction, object]], project: Project
) -> list[Normalized]:
    scrubber = project_scrubber(project)
    events: list[Normalized] = []
    for row, root in transactions:
        started = utc(row.started_at)
        trace = row.trace_id.hex if row.trace_id else None
        spans: list[object] = list(row.spans)
        if isinstance(root, dict):
            spans.append(cast(dict[str, object], root))
        named_transaction = row.duration_ms is not None and (
            root is None or row.op in STREAMED_TRANSACTION_OPS
        )
        route = normalize_message(row.name) if named_transaction else None
        for finding in detect_performance_findings(
            spans, started_at=started, measurements=row.measurements
        ):
            # Trace/span IDs survive streamed-segment adoption by a classic transaction.
            # Grouping metadata may improve later, but must not change this receipt.
            identity = event_id(
                project.id,
                trace or row.id.hex,
                finding.kind,
                finding.anchor,
                finding.signature if finding.kind == "n_plus_one" else "",
            )
            evidence = {
                "transaction_id": row.id.hex,
                "span_ids": finding.span_ids,
                "duration_ms": finding.duration_ms,
                "size_bytes": finding.size_bytes,
            }
            events.append(
                build_event(
                    project.id,
                    scrubber,
                    identity,
                    fingerprint(
                        finding.kind,
                        finding.signature,
                        route
                        if finding.kind in {"slow_http", "large_http_payload", "render_blocking"}
                        else None,
                    ),
                    finding.kind,
                    started,
                    utc(row.received_at),
                    row.name if route is not None else None,
                    environment=row.environment,
                    release=row.release,
                    platform=row.platform,
                    tags=row.tags,
                    trace=row.trace_id,
                    evidence=evidence,
                )
            )
    return events


def build_event(
    project_id: int,
    scrubber: Scrubber,
    identity: UUID,
    digest: bytes,
    kind: str,
    timestamp: datetime,
    received: datetime,
    transaction: str | None,
    *,
    environment: str | None = None,
    release: str | None = None,
    platform: str | None = None,
    tags: dict[str, Any] | None = None,
    trace: UUID | None = None,
    evidence: dict[str, Any],
) -> Normalized:
    title = _TITLES[kind]
    fields = scrubber.scrub(
        {
            "transaction": transaction,
            "environment": environment,
            "release": release,
            "platform": platform,
            "tags": tags or {},
        }
    )
    transaction = fields["transaction"]
    environment = fields["environment"]
    release = fields["release"]
    event_platform: str = fields["platform"] or "other"
    tags = (
        {key: value for key, value in fields["tags"].items() if isinstance(value, str)}
        if isinstance(fields["tags"], dict)
        else {}
    )
    payload = orjson.dumps(
        {
            "event_id": identity.hex,
            "message": title,
            "level": "warning",
            "timestamp": timestamp,
            "platform": event_platform,
            "transaction": transaction,
            "environment": environment,
            "release": release,
            "tags": tags,
            "contexts": {
                "performance": {"type": "performance", "kind": kind, **evidence},
                **({"trace": {"type": "trace", "trace_id": trace.hex}} if trace else {}),
            },
        }
    )
    return Normalized(
        entry=Entry(project_id, "event", identity.hex, int(received.timestamp() * 1000), "", b""),
        event_id=identity,
        received=received,
        timestamp=timestamp,
        group=Group(
            digest,
            title,
            transaction or title,
            "performance",
            {"performanceKind": kind, "groupingStrategy": "performance"},
        ),
        level="warning",
        platform=event_platform,
        release=release,
        environment=environment,
        transaction=transaction,
        user_key=None,
        tags=tags,
        payload=zstandard.compress(payload),
    )
