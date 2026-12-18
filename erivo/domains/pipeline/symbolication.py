import asyncio
import logging
from typing import Any, cast

import orjson
from cachetools import LRUCache
from prometheus_client import Counter
from pydash import flatten, uniq

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.storage import FileStorage
from erivo.domains.ingest.buffer import Entry
from erivo.domains.releases.native import NativeSymbolicator
from erivo.domains.releases.repository import ReleaseRepository
from erivo.domains.releases.service import normalize_path
from erivo.domains.releases.sourcemap import SourceMap

logger = logging.getLogger(__name__)
ERRORS = Counter("erivo_symbolication_errors_total", "Failed symbolication")


class Symbolicator:
    def __init__(
        self,
        database: Database,
        storage: FileStorage,
        settings: Settings,
    ) -> None:
        self._database = database
        self._storage = storage
        self._cache: LRUCache[str, SourceMap] = LRUCache(
            maxsize=settings.SOURCEMAP_CACHE_BYTES,
            getsizeof=lambda value: value.size,
        )
        self._native = NativeSymbolicator(database, storage)

    async def symbolicate(self, entry: Entry) -> bytes:
        payload = entry.payload
        if b"instruction_addr" in payload:
            payload = await self._native.symbolicate(entry.project_id, payload)
        if b"javascript" not in payload and b"node" not in payload:
            return payload
        try:
            data = cast("dict[str, Any]", orjson.loads(payload))
            if data.get("platform") not in ("javascript", "node"):
                return payload

            frames = list(
                flatten(
                    (exception.get("stacktrace") or {}).get("frames", [])
                    for exception in (data.get("exception") or {}).get("values", [])
                )
            )
            if not frames:
                return entry.payload

            release = data.get("release")
            images = (data.get("debug_meta") or {}).get("images", [])
            debug = {
                normalize_path(image.get("code_file") or ""): image.get("debug_id")
                for image in images
                if image.get("debug_id")
            }
            if not release and not debug:
                return entry.payload

            async with self._database.session() as session:
                files = await ReleaseRepository(session).symbolication_files(
                    entry.project_id,
                    uniq(value for value in debug.values() if value),
                    release,
                    data.get("dist") or "",
                )

            changed = False
            for frame in frames:
                path = normalize_path(frame.get("abs_path") or frame.get("filename") or "")
                debug_id = debug.get(path)
                candidates = [
                    row
                    for row in files
                    if (
                        row[0].name.endswith(".map")
                        or row[0].headers.get("content-type") == "application/json"
                    )
                    and (
                        (debug_id and row[0].debug_id == debug_id)
                        or (
                            release
                            and row[0].release_id is not None
                            and normalize_path(row[0].name) == path + ".map"
                        )
                    )
                ]
                if not candidates or not frame.get("lineno"):
                    continue

                row = next(
                    (
                        candidate
                        for candidate in candidates
                        if debug_id and candidate[0].debug_id == debug_id
                    ),
                    candidates[0],
                )
                source_map = self._cache.get(row[0].sha1)
                if source_map is None:
                    source_map = await asyncio.to_thread(
                        SourceMap,
                        await self._storage.get(row[1]),
                    )
                    if source_map.size <= self._cache.maxsize:
                        self._cache[row[0].sha1] = source_map

                mapped = source_map.lookup(
                    int(frame["lineno"]),
                    int(frame.get("colno") or 1),
                )
                if mapped:
                    frame["data"] = (frame.get("data") or {}) | {
                        "original": {
                            key: frame.get(key)
                            for key in ("filename", "lineno", "colno", "function")
                        }
                    }
                    frame.update(mapped)
                    changed = True

            return orjson.dumps(data) if changed else payload
        except Exception:
            ERRORS.inc()
            logger.exception("symbolication_failed")
            return payload
