import fnmatch
from typing import Any

from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache
from erivo.domains.ingest.buffer import Entry, EventBuffer
from erivo.domains.ingest.envelope import TooLargeError
from erivo.domains.ingest.limits import RateLimiter
from erivo.domains.ingest.outcomes import OutcomeSink
from erivo.domains.ingest.recording_limits import RECORDING_ITEM_LIMITS

ERROR_ITEM_TYPES = ("event", "security")

TELEMETRY_ITEM_TYPES = frozenset(
    {
        "transaction",
        "span",
        "session",
        "sessions",
        "check_in",
        "log",
        "user_report",
        "feedback",
        "replay_event",
        "replay_recording",
        "profile",
        "profile_chunk",
        "trace_metric",
    }
)


class EventFilter:
    def __init__(self, settings: dict[str, Any], ip: str, payload: bytes) -> None:
        self._settings = settings
        self._ip = ip
        self._payload = payload

    def blocked(self) -> bool:
        if self._ip in self._settings.get("blocked_ips", []):
            return True
        if self._settings.get("filter_localhost") and (
            self._ip in ("127.0.0.1", "::1") or b"localhost" in self._payload
        ):
            return True
        if self._settings.get("filter_noise") and any(
            marker in self._payload
            for marker in (
                b"ResizeObserver loop",
                b"chrome-extension://",
                b"moz-extension://",
            )
        ):
            return True
        patterns = self._settings.get("message_globs", [])
        if not patterns:
            return False
        message = self._payload.decode("utf8", "replace")
        return any(fnmatch.fnmatch(message, pattern) for pattern in patterns)


class IngestService:
    def __init__(
        self,
        keys: ProjectKeyCache,
        limiter: RateLimiter,
        buffer: EventBuffer,
        outcomes: OutcomeSink,
    ) -> None:
        self._keys = keys
        self._limiter = limiter
        self._buffer = buffer
        self._outcomes = outcomes

    async def resolve_key(self, project_id: int, key: str | None) -> ProjectKey | None:
        if key is None:
            return None
        return await self._keys.get(project_id, key)

    def local_limit(self, key: str, config: ProjectKey, count: int) -> int:
        return self._limiter.local(key, config, count)

    async def quota(self, config: ProjectKey, count: int) -> int:
        return await self._limiter.quota(config, count)

    def record_outcome(
        self,
        project_id: int,
        category: str,
        outcome: str,
        reason: str,
        count: int = 1,
    ) -> None:
        self._outcomes.add(project_id, category, outcome, reason, count)

    def is_filtered(self, settings: dict[str, Any], ip: str, payload: bytes) -> bool:
        return EventFilter(settings, ip, payload).blocked()

    async def enqueue(self, entries: list[Entry]) -> None:
        for entry in entries:
            limit = RECORDING_ITEM_LIMITS.get(entry.type)
            if limit is not None and len(entry.payload) > limit:
                raise TooLargeError(f"{entry.type} item too large")
            # The Python SDK's streamed span batcher flushes around 5 MiB (estimated).
            if entry.type == "span" and len(entry.payload) > 6 * 1024**2:
                raise TooLargeError("span item too large")
            if entry.type in ("log", "session", "sessions") and len(entry.payload) > 1024**2:
                raise TooLargeError(f"{entry.type} item too large")
        if entries:
            await self._buffer.put(entries)
