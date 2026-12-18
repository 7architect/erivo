from datetime import UTC, datetime
from typing import cast
from uuid import UUID

import orjson
import zstandard

from erivo.domains.investigation.schemas import EventEvidence, FrameEvidence

MAX_EVENT_BYTES = 2 * 1024 * 1024


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _get(value: object, key: str) -> object:
    return cast("dict[str, object]", value).get(key) if isinstance(value, dict) else None


def _label(value: object) -> str | None:
    if not isinstance(value, str) or not value or not value.isprintable():
        return None
    return value[:160]


def _frame(value: object) -> FrameEvidence | None:
    filename = _get(value, "filename")
    if isinstance(filename, str):
        # Do not keep full paths, URL queries, or fragments from stack locations.
        filename = filename.split("?", 1)[0].split("#", 1)[0].replace("\\", "/").rsplit("/", 1)[-1]
        if "@" in filename or ":" in filename:
            filename = None
    function = _get(value, "function")
    line = _get(value, "lineno")
    result = FrameEvidence(
        filename=_label(filename),
        function=_label(function),
        line=line if type(line) is int and 0 < line <= 10_000_000 else None,
        in_app=_get(value, "in_app") is True,
    )
    return result if result.filename or result.function or result.line else None


def event_evidence(event_id: UUID, timestamp: datetime, payload: bytes) -> EventEvidence:
    frames: list[FrameEvidence] = []
    try:
        # Bound actual expansion even when the frame omits or misstates its content size.
        with zstandard.ZstdDecompressor().stream_reader(payload) as stream:
            contents = stream.read(MAX_EVENT_BYTES + 1)
        event = orjson.loads(contents) if len(contents) <= MAX_EVENT_BYTES else None
    except (zstandard.ZstdError, orjson.JSONDecodeError):
        event = None
    exceptions = _get(_get(event, "exception"), "values")
    stacks = [_get(event, "stacktrace")]
    if isinstance(exceptions, list):
        stacks.extend(_get(item, "stacktrace") for item in cast("list[object]", exceptions)[-8:])
    for stack in reversed(stacks):
        values = _get(stack, "frames")
        if isinstance(values, list):
            frames.extend(
                frame
                for item in reversed(cast("list[object]", values)[-40:])
                if (frame := _frame(item))
            )
    # Prefer the nearest in-app frames; stack order in the SDK is oldest first.
    frames.sort(key=lambda frame: not frame.in_app)
    return EventEvidence(event_id=event_id, timestamp=as_utc(timestamp), frames=frames[:5])
