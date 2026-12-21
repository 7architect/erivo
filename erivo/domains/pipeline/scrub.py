import re
from typing import Any

from pydantic import JsonValue

SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|session|credit[_-]?card|card[_-]?number|ssn)",
    re.IGNORECASE,
)
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
FILTERED = "[Filtered]"


class Scrubber:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        settings = config or {}
        self._extra_keys = {
            str(key) for key in settings.get("deny_keys", []) if isinstance(key, str)
        }
        self._scrub_ip = bool(settings.get("ip", False))
        self._scrub_email = bool(settings.get("email", False))

    def scrub(self, value: JsonValue | dict[str, Any], key: str | None = None) -> Any:
        if self._scrub_ip and key == "ip_address":
            return FILTERED
        if isinstance(value, dict):
            return {
                item_key: FILTERED
                if self._is_sensitive(str(item_key))
                else self.scrub(item, str(item_key))
                for item_key, item in value.items()
            }
        if isinstance(value, list):
            if len(value) == 2 and isinstance(value[0], str) and self._is_sensitive(value[0]):
                return [value[0], FILTERED]
            return [self.scrub(item) for item in value]
        if isinstance(value, str):
            if key and key.lower() == "email" and self._scrub_email:
                return FILTERED
            if self._scrub_email:
                return EMAIL.sub(FILTERED, value)
        return value

    def _is_sensitive(self, key: str) -> bool:
        return key in self._extra_keys or SENSITIVE_KEY.search(key) is not None
