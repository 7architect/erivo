import hashlib
import re
from fnmatch import fnmatchcase
from typing import Any, cast

from pydantic import JsonValue

from erivo.domains.projects.schemas import (
    DEFAULT_FINGERPRINT,
    FingerprintRule,
    FrameMatch,
    GroupingRules,
    StacktraceRule,
)

VARIABLES = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|\b(?:0x[0-9a-f]+|[a-f0-9]{12,})\b|"
    r"\b\d+(?:\.\d+)?\b|\?[^\s]+",
    re.I,
)
BUILD_HASH = re.compile(r"([.-])[a-f0-9]{6,}(?=\.)", re.I)


# Keep matching work bounded independently of the size and shape of SDK stacktraces.
MAX_RULE_FRAMES = 128
MAX_RULE_VALUE = 1024
RUNTIME_FILES = ("importlib/_bootstrap", "<frozen importlib", "node:internal", "/lib/python")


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
        ownership_paths: tuple[str, ...] = (),
    ) -> None:
        self.hash = hash
        self.title = title
        self.culprit = culprit
        self.type = type
        self.metadata = metadata
        self.ownership_paths = ownership_paths


def _matches(pattern: str | None, value: object, *, path: bool = False) -> bool:
    if pattern is None:
        return True
    if not isinstance(value, str) or len(value) > MAX_RULE_VALUE:
        return False
    if path:
        pattern = pattern.replace("\\", "/")
        value = value.replace("\\", "/")
    return fnmatchcase(value, pattern)


def _matches_frame(match: FrameMatch, frame: dict[str, Any]) -> bool:
    return (
        _matches(match.module, frame.get("module"))
        and _matches(match.function, frame.get("function"))
        and (
            _matches(match.path, frame.get("filename"), path=True)
            or _matches(match.path, frame.get("abs_path"), path=True)
        )
    )


def _chosen_frames(
    frames: list[dict[str, Any]], platform: object, rules: list[StacktraceRule]
) -> list[dict[str, Any]]:
    eligible: list[dict[str, Any]] = []
    in_app: list[dict[str, Any]] = []
    for index, frame in enumerate(frames):
        action = None
        if rules and index >= len(frames) - MAX_RULE_FRAMES:
            frame_platform = frame.get("platform") or platform
            for rule in rules:
                if _matches(rule.match.platform, frame_platform) and _matches_frame(
                    rule.match, frame
                ):
                    action = rule.action
                    break
        if action == "exclude" or (
            action is None
            and any(marker in str(frame.get("filename", "")) for marker in RUNTIME_FILES)
        ):
            continue
        eligible.append(frame)
        if action == "in_app" or (action is None and frame.get("in_app") is True):
            in_app.append(frame)
    return in_app or eligible


def _server_fingerprint(
    rules: list[FingerprintRule],
    platform: object,
    exception_type: object,
    message: object,
    frames: list[dict[str, Any]],
) -> list[str] | None:
    for rule in rules:
        match = rule.match
        if not (
            _matches(match.platform, platform)
            and _matches(match.exception_type, exception_type)
            and _matches(match.message, message)
        ):
            continue
        frame_match = match.frame
        if frame_match is None or any(_matches_frame(frame_match, frame) for frame in frames):
            return rule.fingerprint
    return None


def _mapping(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def fingerprint(
    event: dict[str, Any], *, grouping: str = "default", rules: GroupingRules | None = None
) -> Group:
    exceptions: JsonValue = _mapping(event.get("exception")).get("values")
    exception = _mapping(exceptions[-1]) if isinstance(exceptions, list) and exceptions else {}
    raw_type = exception.get("type")
    raw_value = exception.get("value")
    exception_type = str(raw_type or "Error")
    value = str(raw_value or "")
    logentry = _mapping(event.get("logentry"))
    raw_message = logentry.get("message") or event.get("message") or logentry.get("formatted")
    message = str(raw_message or "Unknown error")
    raw_frames: JsonValue | tuple[JsonValue, ...] = _mapping(exception.get("stacktrace")).get(
        "frames"
    )
    frames = (
        [frame for frame in raw_frames if isinstance(frame, dict)]
        if isinstance(raw_frames, (list, tuple))
        else []
    )
    platform = event.get("platform") or "other"
    custom: list[str] | None = event.get("fingerprint")
    chosen = _chosen_frames(
        frames, platform, rules.stacktrace_rules if rules and not custom else []
    )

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

    if custom:
        # Explicit SDK fingerprints, including {{ default }}, keep their legacy expansion.
        strategy = "sdk"
    else:
        if strategy == "stack" and grouping == "stack_message":
            strategy = "stack_message"
            parts.append(normalize_message(value))
        if rules and rules.fingerprint_rules:
            custom = _server_fingerprint(
                rules.fingerprint_rules,
                platform,
                raw_type,
                raw_value if exception else raw_message,
                frames[-MAX_RULE_FRAMES:],
            )
            if custom:
                strategy = "server_rule"
    if custom:
        parts = [
            part
            for item in custom
            for part in (parts if item == DEFAULT_FINGERPRINT else [str(item)])
        ]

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
        ownership_paths=tuple(
            dict.fromkeys(
                filename
                for frame in reversed(chosen[-20:])
                if isinstance(filename := frame.get("filename"), str) and filename
            )
        ),
    )
