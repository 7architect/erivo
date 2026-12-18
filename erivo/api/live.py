import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any, cast

import orjson
from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Request
from redis.asyncio import Redis
from starlette.responses import StreamingResponse

from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.repository import IdentityRepository
from erivo.domains.identity.service import digest
from erivo.domains.ingest.auth import ProjectKeyCache
from erivo.domains.organizations.service import OrganizationService
from erivo.domains.projects.models import Project
from erivo.domains.projects.visibility import project_scope

logger = logging.getLogger(__name__)


class LiveService:
    def __init__(self, redis: Redis, key_cache: ProjectKeyCache, database: Database) -> None:
        self._database = database
        self._redis = redis
        self._key_cache = key_cache
        self._subscribers: defaultdict[int, set[asyncio.Queue[bytes]]] = defaultdict(set)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.subscribe("project:invalidate")
                    await pubsub.psubscribe("live:*")
                    while not stop.is_set():
                        message = await pubsub.get_message(
                            ignore_subscribe_messages=True,
                            timeout=1,
                        )
                        if not message:
                            continue
                        self._handle(message)
            except Exception:
                logger.exception("pubsub_failed")
                await asyncio.sleep(1)

    def _handle(self, message: dict[str, Any]) -> None:
        channel = cast("bytes", message["channel"]).decode()
        data = cast("bytes", message["data"])
        if channel == "project:invalidate":
            self._key_cache.invalidate(int(data))
            return
        organization_id = int(channel.split(":")[1])
        for queue in tuple(self._subscribers[organization_id]):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(data)

    async def visible_batch(
        self,
        organization_id: int,
        token_hash: str,
        data: bytes,
    ) -> bytes | None:
        items = orjson.loads(data)["issues"]
        ids = {int(item["projectId"]) for item in items}
        async with self._database.session() as session:
            # Streams outlive the authorization at handshake. Recheck before disclosure.
            user = await IdentityRepository(session).find_authenticated(token_hash)
            if user is None:
                return None
            user.require_scope("event:read", "event:write", "event:admin")
            projects = {
                str(project_id)
                for project_id in await session.scalars(
                    project_scope(user, organization_id).where(Project.id.in_(ids))
                )
            }
        issues = [item for item in items if item["projectId"] in projects]
        if not issues:
            return None
        return orjson.dumps({"type": "batch", "issues": issues})

    def subscribe(self, organization_id: int) -> asyncio.Queue[bytes]:
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)
        self._subscribers[organization_id].add(queue)
        return queue

    def unsubscribe(self, organization_id: int, queue: asyncio.Queue[bytes]) -> None:
        self._subscribers[organization_id].discard(queue)


router = APIRouter(route_class=DishkaRoute, tags=["live"])


@router.get("/api/stream/{org}/")
async def stream(
    org: str,
    request: Request,
    user: FromDishka[AuthenticatedUser],
    live: FromDishka[LiveService],
    organizations: FromDishka[OrganizationService],
) -> StreamingResponse:
    user.require_scope("event:read", "event:write", "event:admin")
    access = await organizations.get(user, org)
    organization_id = access.organization.id
    token_hash = digest(request.headers["authorization"][7:].strip())

    async def generate() -> AsyncIterator[bytes]:
        queue = live.subscribe(organization_id)
        try:
            yield b": connected\n\n"
            while not await request.is_disconnected():
                try:
                    async with asyncio.timeout(15):
                        while True:
                            data = await queue.get()
                            visible = await live.visible_batch(organization_id, token_hash, data)
                            if visible is not None:
                                break
                    yield b"event: batch\ndata: " + visible + b"\n\n"
                except TimeoutError:
                    yield b": heartbeat\n\n"
        finally:
            live.unsubscribe(organization_id, queue)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
