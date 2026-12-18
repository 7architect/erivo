from dataclasses import dataclass
from typing import Any, cast

import orjson
import zstandard


@dataclass(frozen=True, slots=True)
class EventFilters:
    level: str | None
    environment: str | None
    tags: dict[str, str]

    @classmethod
    def parse(cls, values: dict[str, Any]) -> "EventFilters | None":
        level = values.get("level") or None
        environment = values.get("environment") or None
        tags = values.get("tags", {})
        if not isinstance(tags, dict):
            return None
        mapping = cast("dict[Any, Any]", tags)
        if (
            (level is not None and not isinstance(level, str))
            or (environment is not None and not isinstance(environment, str))
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items())
        ):
            return None
        return cls(level, environment, mapping)

    def matches_tags(self, tags: dict[str, str]) -> bool:
        return all(tags.get(key) == value for key, value in self.tags.items())


def legacy_event_tags(payload: bytes) -> dict[str, str]:
    """Recover normalized tags from a stored, already scrubbed legacy payload."""
    try:
        decoded = orjson.loads(zstandard.ZstdDecompressor().decompress(payload))
        if not isinstance(decoded, dict):
            return {}
        data = cast("dict[str, Any]", decoded)
        raw: dict[Any, Any] = dict(data.get("tags") or {})
    except (zstandard.ZstdError, ValueError, TypeError):
        return {}
    tags = {str(key)[:32]: str(value)[:200] for key, value in list(raw.items())[:50]}
    for key in (
        "release",
        "environment",
        "platform",
        "level",
        "server_name",
        "logger",
        "transaction",
    ):
        if value := data.get(key):
            tags[key] = str(value)[:200]
    contexts: Any = data.get("contexts")
    if isinstance(contexts, dict):
        for name in ("browser", "os", "device"):
            context = cast("dict[str, Any]", contexts).get(name)
            if isinstance(context, dict) and (value := cast("dict[str, Any]", context).get("name")):
                tags[name] = str(value)[:200]
    return tags
