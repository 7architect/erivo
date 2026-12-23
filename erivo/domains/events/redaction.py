import re
from typing import Any

from pydantic import JsonValue

SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|session|credit[_-]?card|card[_-]?number|ssn)",
    re.IGNORECASE,
)
FILTERED = "[Filtered]"


def redact_event(value: JsonValue) -> Any:
    if isinstance(value, dict):
        return {
            key: FILTERED if SENSITIVE_KEY.search(str(key)) else redact_event(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], str) and SENSITIVE_KEY.search(value[0]):
            return [value[0], FILTERED]
        return [redact_event(item) for item in value]
    return value
