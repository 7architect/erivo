import hashlib
import re
from typing import Any

VARIABLES = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|\b(?:0x[0-9a-f]+|[a-f0-9]{12,})\b|"
    r"\b\d+(?:\.\d+)?\b|\?[^\s]+",
    re.I,
)
BUILD_HASH = re.compile(r"([.-])[a-f0-9]{6,}(?=\.)", re.I)


def normalize_message(value: str) -> str:
    return " ".join(VARIABLES.sub("<var>", value).split())


class Group:
    def __init__(
        self,
        hash: bytes,
        title: str,
        culprit: str,
        type: str,
        metadata: dict[str, Any],
    ) -> None:
        self.hash = hash
        self.title = title
        self.culprit = culprit
        self.type = type
        self.metadata = metadata


def fingerprint(event: dict[str, Any], *, grouping: str = "default") -> Group:
    exceptions = (event.get("exception") or {}).get("values") or []
    exception = exceptions[-1] if exceptions else {}
    exception_type = str(exception.get("type") or "Error")
    value = str(exception.get("value") or "")
    logentry = event.get("logentry") or {}
    message = str(
        logentry.get("message")
        or event.get("message")
        or logentry.get("formatted")
        or "Unknown error"
    )
    frames = (exception.get("stacktrace") or {}).get("frames") or []
    eligible = [
        frame
        for frame in frames
        if not any(
            marker in str(frame.get("filename", ""))
            for marker in (
                "importlib/_bootstrap",
                "<frozen importlib",
                "node:internal",
                "/lib/python",
            )
        )
    ]
    chosen = [frame for frame in eligible if frame.get("in_app") is True] or eligible

    strategy = "message"
    if exception and chosen:
        strategy = "stack"
        parts = [exception_type]
        for frame in chosen:
            filename = BUILD_HASH.sub(
                r"\1<build>",
                str(frame.get("module") or frame.get("filename") or ""),
            )
            function = str(frame.get("function") or "")
            if function in ("", "?", "<anonymous>"):
                function = re.sub(
                    r"[\s\d]+",
                    "",
                    str(frame.get("context_line") or ""),
                )
            parts.extend((filename, function))
    elif exception:
        parts = [exception_type, normalize_message(value)]
    else:
        parts = [normalize_message(message)]

    custom = event.get("fingerprint") or []
    if custom:
        strategy = "sdk"
        # Preserve the legacy expansion of explicit SDK fingerprints, including {{ default }}.
        parts = [
            part for item in custom for part in (parts if item == "{{ default }}" else [str(item)])
        ]
    elif strategy == "stack" and grouping == "stack_message":
        strategy = "stack_message"
        parts.append(normalize_message(value))

    last = chosen[-1] if chosen else {}
    metadata = (
        {
            "type": exception_type,
            "value": value,
            "filename": last.get("filename"),
            "function": last.get("function"),
        }
        if exception
        else {"value": message}
    )
    metadata["groupingStrategy"] = strategy
    title = (f"{exception_type}: {value}" if exception else message)[:512]
    culprit = str(
        event.get("transaction")
        or " in ".join(str(last[key]) for key in ("function", "filename") if last.get(key))
    )[:512]
    return Group(
        hash=hashlib.blake2b(
            "\0".join(parts).encode(),
            digest_size=16,
        ).digest(),
        title=title,
        culprit=culprit,
        type="error" if exception else "default",
        metadata=metadata,
    )
