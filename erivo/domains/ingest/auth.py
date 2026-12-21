import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class ProjectKey:
    project_id: int
    active: bool
    count: int = 0
    window: int = 60
    settings: dict[str, Any] = field(default_factory=dict[str, Any])


class ProjectKeyCache:
    def __init__(
        self,
        loader: Callable[[int, str], Awaitable[ProjectKey | None]],
        maxsize: int = 20000,
    ) -> None:
        self._loader = loader
        self._maxsize = maxsize
        self._values: OrderedDict[tuple[int, str], tuple[float, ProjectKey | None]] = OrderedDict()
        self._inflight: dict[tuple[int, str], asyncio.Task[ProjectKey | None]] = {}

    async def get(self, project_id: int, key: str) -> ProjectKey | None:
        cache_key = (project_id, key)
        cached = self._values.get(cache_key)
        if cached is not None and cached[0] > time.monotonic():
            self._values.move_to_end(cache_key)
            return cached[1]

        task = self._inflight.get(cache_key)
        if task is None:
            task = asyncio.create_task(self._load(cache_key), name=f"key-{project_id}")
            self._inflight[cache_key] = task
        return await asyncio.shield(task)

    async def _load(self, cache_key: tuple[int, str]) -> ProjectKey | None:
        try:
            value = await self._loader(*cache_key)
            ttl = 45 if value is not None else 30
            self._values[cache_key] = (time.monotonic() + ttl, value)
            self._values.move_to_end(cache_key)
            while len(self._values) > self._maxsize:
                self._values.popitem(last=False)
            return value
        finally:
            self._inflight.pop(cache_key, None)

    def invalidate(self, project_id: int) -> None:
        for key in list(self._values):
            if key[0] == project_id:
                self._values.pop(key, None)


def public_key(header: str, query: str | None, dsn: str | None) -> str | None:
    if header.lower().startswith("sentry "):
        for part in header[7:].split(","):
            name, _, value = part.strip().partition("=")
            if name == "sentry_key" and value:
                return value.strip()
    if query:
        return query
    if dsn:
        try:
            return urlsplit(dsn).username
        except ValueError:
            return None
    return None
