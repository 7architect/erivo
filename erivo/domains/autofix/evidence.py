"""Resolve one sampled event. Only allowlisted evidence crosses the agent boundary."""

import asyncio
import re
from dataclasses import dataclass
from typing import Any, cast

import orjson
import zstandard

from erivo.core.db import Database
from erivo.domains.autofix.evidence_repository import EvidenceRepository
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.runtime import ExecutionError
from erivo.domains.investigation.evidence import MAX_EVENT_BYTES
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.projects.models import Project
from erivo.domains.suspects.ranking import stack_frames

_TYPE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*")
_NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}")


@dataclass(frozen=True, slots=True)
class Evidence:
    project: Project
    release: str
    paths: list[str]
    context: dict[str, Any]


def _exception_type(event: dict[str, Any]) -> str | None:
    exception = event.get("exception")
    if isinstance(exception, dict):
        values = cast("dict[str, Any]", exception).get("values")
        if isinstance(values, list) and values:
            last = cast("list[object]", values)[-1]
            if isinstance(last, dict):
                name = cast("dict[str, Any]", last).get("type")
                if isinstance(name, str) and len(name) <= 100 and _TYPE.fullmatch(name):
                    return name
    return None


def _extract(project: Project, release: str, payload: bytes) -> Evidence:
    try:
        decoder = zstandard.ZstdDecompressor(max_window_size=MAX_EVENT_BYTES)
        with decoder.stream_reader(payload) as stream:
            raw = stream.read(MAX_EVENT_BYTES + 1)
        if len(raw) > MAX_EVENT_BYTES:
            raise ExecutionError("event_too_large")
        data: object = orjson.loads(raw)
        if not isinstance(data, dict):
            raise ExecutionError("invalid_event")
        # Retained payloads predate changes to the project's scrubbing policy.
        config = project.settings.get("scrub")
        scrubber = Scrubber(cast("dict[str, Any]", config) if isinstance(config, dict) else None)
        event = cast("dict[str, Any]", scrubber.scrub(cast("dict[str, Any]", data)))
    except (zstandard.ZstdError, orjson.JSONDecodeError, RecursionError) as exc:
        raise ExecutionError("invalid_event") from exc

    paths: list[str] = []
    frames: list[dict[str, Any]] = []
    for frame in stack_frames(event):
        path = frame.path.split("?", 1)[0].split("#", 1)[0]
        filename = path.rsplit("/", 1)[-1]
        if not _NAME.fullmatch(filename) or not path.isprintable():
            continue
        # Match path suffixes against GitHub locally. Only send basenames to the model.
        paths.append(path)
        line = frame.line if frame.line and frame.line <= 10_000_000 else None
        frames.append({"filename": filename, "line": line})
    if not frames:
        raise ExecutionError("missing_frames")
    context: dict[str, Any] = {"frames": frames}
    if name := _exception_type(event):
        context["exception_type"] = name
    return Evidence(project, release, paths, context)


async def load_evidence(database: Database, run: AutoFixRun) -> Evidence:
    if not run.event_id:
        raise ExecutionError("missing_event")
    async with database.session() as session:
        repo = EvidenceRepository(session)
        row = await repo.event(run)
        if not row:
            raise ExecutionError("missing_event")
        project, version, payload = row
        if not version:
            raise ExecutionError("missing_release")
        ref = await repo.release_ref(project, version)
    return await asyncio.to_thread(_extract, project, ref or version, payload)
