import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import orjson
import zstandard
from pydantic import JsonValue

from erivo.domains.suspects.provider import ChangedFile, Commit, Repository
from erivo.domains.suspects.schemas import Evidence, Suspect

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d{1,9})(?:,\d+)? @@")
_POINTS = {"line": 12, "near_line": 8, "path": 5, "suffix": 2}


@dataclass(frozen=True, slots=True)
class Frame:
    path: str
    line: int | None


def stack_frames(payload: bytes | dict[str, JsonValue]) -> list[Frame]:
    if isinstance(payload, bytes):
        try:
            raw = zstandard.ZstdDecompressor().decompress(payload, max_output_size=8 * 1024 * 1024)
            event: JsonValue = orjson.loads(raw)
        except (zstandard.ZstdError, ValueError):
            return []
    else:
        event = payload
    if not isinstance(event, dict):
        return []
    frames: list[tuple[Frame, bool]] = []
    exception = event.get("exception")
    if isinstance(exception, dict) and isinstance(values := exception.get("values"), list):
        for value in values[-4:]:
            if isinstance(value, dict):
                frames.extend(_stack(value.get("stacktrace")))
    if not frames:
        frames = _stack(event.get("stacktrace"))
    if not frames:
        frames = _crashed_threads(event.get("threads"))
    preferred = [frame for frame, in_app in reversed(frames) if in_app]
    return list(dict.fromkeys(preferred or [frame for frame, _ in reversed(frames)]))[:12]


def _crashed_threads(threads: JsonValue) -> list[tuple[Frame, bool]]:
    if not isinstance(threads, dict) or not isinstance(values := threads.get("values"), list):
        return []
    return [
        frame
        for thread in values[:30]
        if isinstance(thread, dict) and thread.get("crashed") is True
        for frame in _stack(thread.get("stacktrace"))
    ]


def _stack(stack: JsonValue) -> list[tuple[Frame, bool]]:
    if not isinstance(stack, dict) or not isinstance(frames := stack.get("frames"), list):
        return []
    result: list[tuple[Frame, bool]] = []
    for frame in frames[-50:]:
        if not isinstance(frame, dict):
            continue
        path = _path(frame.get("filename")) or _path(frame.get("abs_path"))
        if path:
            line = frame.get("lineno")
            result.append(
                (
                    Frame(path, line if type(line) is int and line > 0 else None),
                    frame.get("in_app") is True,
                )
            )
    return result


def _path(value: object) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 1024 or value.startswith(("<", "[")):
        return None
    path = value.replace("\\", "/")
    if "://" in path:
        try:
            path = urlsplit(path).path
        except ValueError:
            return None
    parts = [part for part in path.split("/") if part not in ("", ".")]
    return "/".join(parts) if parts and ".." not in parts else None


def rank_commit(
    repository: Repository, commit: Commit, files: list[ChangedFile], frames: list[Frame]
) -> Suspect | None:
    evidence: dict[str, Evidence] = {}
    for file in files:
        matches = [match for frame in frames if (match := _match(file, frame)) is not None]
        if not matches:
            continue
        best: Literal["line", "near_line", "path", "suffix"] = (
            "path" if "path" in matches else "suffix"
        )
        if file.patch:
            lines = {
                frame.line
                for frame in frames
                if frame.line is not None and _path_match(file.path, frame.path) == best
            }
            distance = _added_line_distance(file.patch, lines)
            if distance == 0:
                best = "line"
            elif distance is not None and distance <= 3:
                best = "near_line"
        evidence[file.path] = Evidence(path=file.path, match=best)
    if not evidence:
        return None
    ranked = sorted(evidence.values(), key=lambda item: (-_POINTS[item.match], item.path))[:8]
    prefix = "/commit/" if repository.provider == "github" else "/-/commit/"
    return Suspect(
        sha=commit.sha,
        url=f"{repository.web}{prefix}{commit.sha}",
        author=commit.author,
        author_login=commit.login,
        message=commit.message,
        date=commit.date,
        score=sum(_POINTS[item.match] for item in ranked),
        evidence=ranked,
    )


def _match(file: ChangedFile, frame: Frame) -> Literal["path", "suffix"] | None:
    match = _path_match(file.path, frame.path)
    return match or (_path_match(file.old_path, frame.path) if file.old_path else None)


def _path_match(path: str, frame: str) -> Literal["path", "suffix"] | None:
    if frame == path:
        return "path"
    if frame.endswith(f"/{path}"):
        return "path" if "/" in path else "suffix"
    if path.endswith(f"/{frame}"):
        return "path" if "/" in frame else "suffix"
    return None


def _added_line_distance(patch: str, lines: set[int]) -> int | None:
    if not lines:
        return None
    number: int | None = None
    best = 4
    for text in patch.splitlines():
        if hunk := _HUNK.match(text):
            number = int(hunk[1])
        elif number is not None:
            if text.startswith("+"):
                best = min(best, *(abs(number - target) for target in lines))
                if best == 0:
                    return 0
                number += 1
            elif text.startswith(" "):
                number += 1
    return best if best < 4 else None
