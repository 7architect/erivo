import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import msgspec
import orjson
import zstandard
from pydantic import JsonValue

from erivo.domains.ingest.buffer import Entry
from erivo.domains.pipeline.fingerprint import Group, fingerprint
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.projects.schemas import GroupingRules


class RawEvent(msgspec.Struct):
    event_id: str | None = None
    timestamp: str | float | None = None
    platform: str | None = None
    level: str | None = None
    logger: str | None = None
    transaction: str | None = None
    release: str | None = None
    environment: str | None = None
    server_name: str | None = None
    message: str | None = None
    logentry: dict[str, Any] | None = None
    exception: dict[str, Any] | list[Any] | None = None
    stacktrace: Any = None
    breadcrumbs: Any = None
    fingerprint: list[str] | None = None
    tags: dict[str, Any] | list[list[str]] | None = None
    user: dict[str, Any] | None = None
    request: dict[str, Any] | None = None
    sdk: dict[str, Any] | None = None
    contexts: dict[str, Any] | None = None
    debug_meta: dict[str, Any] | None = None
    dist: str | None = None


@dataclass(frozen=True, slots=True)
class Normalized:
    entry: Entry
    event_id: UUID
    received: datetime
    timestamp: datetime
    group: Group
    level: str
    platform: str
    release: str | None
    environment: str | None
    transaction: str | None
    user_key: str | None
    tags: dict[str, str]
    payload: bytes

    @property
    def hour(self) -> datetime:
        return self.timestamp.replace(minute=0, second=0, microsecond=0)

    @property
    def receive_hour(self) -> datetime:
        return self.received.replace(minute=0, second=0, microsecond=0)


def timestamp(value: str | float | None, received: datetime) -> datetime:
    try:
        if isinstance(value, str):
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        elif value is None:
            return received
        else:
            result = datetime.fromtimestamp(value, UTC)
        if result.tzinfo is None:
            result = result.replace(tzinfo=UTC)
        result = result.astimezone(UTC)
        return received if result > received + timedelta(minutes=1) else result
    except (ValueError, TypeError, OverflowError, OSError):
        return received


def normalize(
    entry: Entry,
    payload: bytes | None = None,
    scrubber: Scrubber | None = None,
    *,
    grouping: str = "default",
    rules: GroupingRules | None = None,
) -> Normalized:
    raw = payload if payload is not None else entry.payload
    event = msgspec.json.decode(raw, type=RawEvent)
    data = cast(dict[str, Any], msgspec.to_builtins(event))
    if isinstance(event.exception, list):
        data["exception"] = {"values": event.exception}
    if event.message:
        data["message"] = event.message[:8192]

    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    user = dict(event.user or {})
    if user.get("ip_address") == "{{auto}}":
        user["ip_address"] = entry.ip
        data["user"] = user

    identity = user.get("id") or user.get("email") or user.get("ip_address")
    user_key = hashlib.sha256(str(identity).encode()).hexdigest() if identity else None

    raw_tags = dict(event.tags or {})
    tags = {str(key)[:32]: str(value)[:200] for key, value in list(raw_tags.items())[:50]}
    for key in (
        "release",
        "environment",
        "platform",
        "level",
        "server_name",
        "logger",
        "transaction",
    ):
        value = data.get(key)
        if value:
            tags[key] = str(value)[:200]

    for name in ("browser", "os", "device"):
        context: JsonValue = (event.contexts or {}).get(name)
        if isinstance(context, dict) and context.get("name"):
            tags[name] = str(context["name"])[:200]

    if scrubber is not None:
        data = cast(dict[str, Any], scrubber.scrub(data))
        tags = cast(dict[str, str], scrubber.scrub(tags))
    clean_payload = orjson.dumps(data)

    return Normalized(
        entry=entry,
        event_id=UUID(entry.event_id),
        received=received,
        timestamp=timestamp(event.timestamp, received),
        group=fingerprint(data, grouping=grouping, rules=rules),
        level=str(event.level or "error")[:32],
        platform=str(event.platform or "other")[:64],
        release=event.release,
        environment=event.environment,
        transaction=event.transaction,
        user_key=user_key,
        tags=tags,
        payload=zstandard.ZstdCompressor(level=3).compress(clean_payload),
    )
