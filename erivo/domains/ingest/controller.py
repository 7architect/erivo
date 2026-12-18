import time
from typing import Any, cast
from uuid import uuid4

import msgspec
from redis.exceptions import RedisError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from erivo.core.settings import Settings
from erivo.domains.ingest.auth import public_key
from erivo.domains.ingest.buffer import BufferFullError, Entry
from erivo.domains.ingest.compression import read_body
from erivo.domains.ingest.envelope import (
    Envelope,
    EnvelopeError,
    TooLargeError,
    normalize_id,
    parse_envelope,
)
from erivo.domains.ingest.service import ERROR_ITEM_TYPES, TELEMETRY_ITEM_TYPES, IngestService

ITEM_HANDLERS = {
    "event": "error",
    "security": "error",
    "span": "span",
    "attachment": "attachment",
    "transaction": "transaction",
    "session": "session",
    "sessions": "session",
    "check_in": "monitor",
    "log": "log",
    "profile": "profile",
    "profile_chunk": "profile",
    "replay_event": "replay",
    "replay_recording": "replay",
    "trace_metric": "metric",
    "client_report": "internal",
    "user_report": "feedback",
    "feedback": "feedback",
}

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "*",
    "Access-Control-Expose-Headers": "X-Sentry-Error, X-Sentry-Rate-Limits, Retry-After",
}


class LegacyEvent(msgspec.Struct):
    event_id: str | None = None


def error_response(status: int, message: str, retry: int = 0) -> JSONResponse:
    headers = CORS | {"X-Sentry-Error": message}
    if retry:
        headers["Retry-After"] = str(retry)
    if status == 429:
        headers["X-Sentry-Rate-Limits"] = f"{retry}:error;attachment:key:quota_exceeded"
    return JSONResponse({"detail": message}, status_code=status, headers=headers)


class IngestController:
    def __init__(self, settings: Settings, service: IngestService) -> None:
        self._settings = settings
        self._service = service

    async def __call__(self, request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=CORS)

        project_id = int(request.path_params["project_id"])
        kind = cast("str", request.path_params["kind"])
        if kind not in ("envelope", "store", "security"):
            return error_response(404, "unknown ingest route")

        try:
            data = await read_body(request, self._settings.INGEST_MAX_ENVELOPE_BYTES)
            envelope = self._parse(kind, data)
            key = public_key(
                request.headers.get("x-sentry-auth", ""),
                request.query_params.get("sentry_key"),
                envelope.dsn if envelope else None,
            )
            config = await self._service.resolve_key(project_id, key)
            if config is None:
                return error_response(401, "invalid project key")
            if not config.active:
                return error_response(403, "disabled project key")

            ip = request.client.host if request.client else ""
            event_id, items = self._items(kind, data, envelope)
            count = sum(item_type in ERROR_ITEM_TYPES for item_type, _, _ in items)
            retry = self._service.local_limit(key or "", config, count)
            if not retry and count:
                retry = await self._service.quota(config, count)
            if retry:
                self._service.record_outcome(
                    project_id,
                    "error",
                    "rate_limited",
                    "quota_exceeded",
                    count,
                )
                return error_response(429, "rate limited", retry)

            entries = self._entries(project_id, event_id, items, ip, config.settings)
            await self._service.enqueue(entries)
            return JSONResponse({"id": event_id}, headers=CORS)

        except TooLargeError as exc:
            return error_response(413, str(exc))
        except (EnvelopeError, ValueError) as exc:
            self._service.record_outcome(project_id, "error", "invalid", "invalid_envelope")
            return error_response(400, str(exc))
        except (RedisError, BufferFullError):
            return error_response(503, "ingest unavailable", 5)

    def _parse(self, kind: str, data: bytes) -> Envelope | None:
        if kind != "envelope":
            return None
        return parse_envelope(
            data,
            self._settings.INGEST_MAX_EVENT_BYTES,
            self._settings.INGEST_MAX_ATTACHMENT_BYTES,
        )

    def _items(
        self,
        kind: str,
        data: bytes,
        envelope: Envelope | None,
    ) -> tuple[str, list[tuple[str, bytes, str]]]:
        if kind == "store":
            if len(data) > self._settings.INGEST_MAX_EVENT_BYTES:
                raise TooLargeError("event too large")
            event_id = normalize_id(msgspec.json.decode(data, type=LegacyEvent).event_id)
            return event_id, [("event", data, "")]
        if envelope is not None:
            return (
                envelope.event_id,
                [(item.type, bytes(item.payload), item.filename or "") for item in envelope.items],
            )
        return uuid4().hex, [("security", data, "")]

    def _entries(
        self,
        project_id: int,
        event_id: str,
        items: list[tuple[str, bytes, str]],
        ip: str,
        filters: dict[str, Any],
    ) -> list[Entry]:
        entries: list[Entry] = []
        now = int(time.time() * 1000)
        feedback_only = any(kind == "feedback" for kind, _, _ in items) and not any(
            kind in ERROR_ITEM_TYPES for kind, _, _ in items
        )
        for item_type, payload, filename in items:
            category = ITEM_HANDLERS.get(item_type, "unknown")
            is_error = item_type in ERROR_ITEM_TYPES
            if item_type == "security" and len(payload) > self._settings.INGEST_MAX_EVENT_BYTES:
                raise TooLargeError("event too large")
            if (item_type == "attachment" and feedback_only) or (
                not is_error and item_type != "attachment" and item_type not in TELEMETRY_ITEM_TYPES
            ):
                self._service.record_outcome(
                    project_id,
                    category,
                    "dropped",
                    "unsupported",
                )
                continue
            if is_error and self._service.is_filtered(filters, ip, payload):
                self._service.record_outcome(
                    project_id,
                    category,
                    "filtered",
                    "project_filter",
                )
                continue
            entries.append(
                Entry(
                    project_id=project_id,
                    type=item_type,
                    event_id=event_id,
                    received_ms=now,
                    ip=ip,
                    payload=payload,
                    filename=filename,
                )
            )
        return entries
