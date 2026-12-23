from typing import Any, TypeGuard

import orjson

MAX_TOOL_BYTES = 256 * 1024
MAX_FRAMES = 30
MAX_BREADCRUMBS = 50
MAX_SPANS = 200


def _object(value: object) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def _array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _records(value: object) -> list[dict[str, Any]]:
    if not _array(value):
        return []
    return [row for row in value if _object(row)]


def compact_event(event: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        key: event[key]
        for key in (
            "eventID",
            "id",
            "groupID",
            "dateCreated",
            "timestamp",
            "level",
            "platform",
            "type",
            "title",
            "message",
            "culprit",
            "release",
            "environment",
            "transaction",
        )
        if key in event
    }

    exception = event.get("exception")
    if _object(exception):
        result["exception"] = {
            "values": [_compact_exception(value) for value in _records(exception.get("values"))]
        }

    breadcrumbs = event.get("breadcrumbs")
    if _object(breadcrumbs):
        values = _records(breadcrumbs.get("values"))
        result["breadcrumbs"] = [
            {
                key: item[key]
                for key in ("timestamp", "type", "category", "level", "message")
                if key in item
            }
            for item in values[-MAX_BREADCRUMBS:]
        ]

    tags = event.get("tags")
    if _object(tags):
        result["tags"] = tags

    contexts = event.get("contexts")
    trace = contexts.get("trace") if _object(contexts) else None
    if _object(trace):
        result["trace"] = {
            key: trace[key]
            for key in ("trace_id", "span_id", "parent_span_id", "op", "status")
            if key in trace
        }

    request = event.get("request")
    if _object(request):
        result["request"] = {
            key: request[key] for key in ("url", "method", "status_code") if key in request
        }

    user = event.get("user")
    if _object(user):
        result["user"] = {key: user[key] for key in ("id",) if key in user}

    return fit(result)


def _compact_exception(value: dict[str, Any]) -> dict[str, Any]:
    result = {key: value[key] for key in ("type", "value", "module", "mechanism") if key in value}
    stacktrace = value.get("stacktrace")
    if _object(stacktrace):
        frames = _records(stacktrace.get("frames"))
        result["stacktrace"] = {
            "frames": [
                {
                    key: frame[key]
                    for key in (
                        "filename",
                        "abs_path",
                        "function",
                        "module",
                        "lineno",
                        "colno",
                        "in_app",
                    )
                    if key in frame
                }
                for frame in frames[-MAX_FRAMES:]
            ]
        }
    return result


def compact_transaction(transaction: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: transaction[key]
        for key in (
            "id",
            "project_id",
            "trace_id",
            "span_id",
            "parent_span_id",
            "name",
            "op",
            "status",
            "startedAt",
            "durationMs",
            "platform",
            "release",
            "environment",
            "tags",
            "measurements",
        )
        if key in transaction
    }
    spans = transaction.get("spans")
    if _array(spans):
        result["spans"] = [
            {
                key: span[key]
                for key in (
                    "span_id",
                    "parent_span_id",
                    "op",
                    "description",
                    "start_timestamp",
                    "timestamp",
                    "status",
                    "tags",
                )
                if key in span
            }
            for span in _records(spans[:MAX_SPANS])
        ]
        result["span_count"] = len(spans)
    return fit(result)


def compact_user_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        key: report[key]
        for key in ("id", "eventId", "name", "comments", "timestamp")
        if key in report
    }


def fit(payload: dict[str, Any]) -> dict[str, Any]:
    if len(orjson.dumps(payload)) <= MAX_TOOL_BYTES:
        return payload

    payload = {**payload, "truncated": True}
    if "recent_events" in payload:
        payload["recent_events"] = []
        if len(orjson.dumps(payload)) > MAX_TOOL_BYTES:
            payload["latest_event"] = None
    if "breadcrumbs" in payload:
        payload["breadcrumbs"] = payload["breadcrumbs"][-10:]
    if "events" in payload:
        payload["events"] = payload["events"][:2]
    for value in _records(payload.get("exception", {}).get("values")):
        stacktrace = value.get("stacktrace")
        if _object(stacktrace):
            stacktrace["frames"] = _records(stacktrace.get("frames"))[-10:]
    if "spans" in payload:
        payload["spans"] = payload["spans"][:50]
    if len(orjson.dumps(payload)) <= MAX_TOOL_BYTES:
        return payload

    summary = payload.get("issue") or payload
    return {
        "truncated": True,
        "reason": "response exceeded MCP size limit",
        "summary": {
            key: str(summary[key])[:1024]
            for key in ("eventID", "id", "title", "message", "level", "timestamp")
            if isinstance(summary.get(key), (int, float, str))
        },
    }
