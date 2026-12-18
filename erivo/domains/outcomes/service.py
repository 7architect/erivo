import asyncio
import logging
from collections import Counter
from datetime import UTC, datetime
from typing import cast

import orjson
from redis.asyncio import Redis

from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.outcomes.models import Outcome
from erivo.domains.outcomes.repository import OutcomeRepository
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.visibility import project_scope

logger = logging.getLogger(__name__)

OutcomeKey = tuple[int, str, str, str, str]


class OutcomeService:
    def __init__(self, database: Database, redis: Redis) -> None:
        self._database = database
        self._redis = redis
        self._counts: Counter[OutcomeKey] = Counter()

    def add(
        self,
        project_id: int,
        category: str,
        outcome: str,
        reason: str,
        count: int = 1,
    ) -> None:
        hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0).isoformat()
        self._counts[(project_id, hour, category, outcome, reason)] += count

    async def flush(self) -> None:
        batch = self._counts
        self._counts = Counter()
        if not batch:
            return
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                for key, count in batch.items():
                    pipe.hincrby("outcomes:pending", orjson.dumps(key), count)
                await pipe.execute()
        except Exception:
            self._counts.update(batch)
            raise

    async def flush_loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.flush()
            except Exception:
                logger.exception("outcomes_flush_failed")
            try:
                async with asyncio.timeout(3):
                    await stop.wait()
            except TimeoutError:
                pass

    async def drain(self) -> None:
        processing = "outcomes:processing"
        if not await self._redis.exists(processing) and await self._redis.exists(
            "outcomes:pending"
        ):
            await self._redis.renamenx("outcomes:pending", processing)

        batch = cast("dict[bytes, bytes]", await self._redis.hgetall(processing))
        if not batch:
            return

        rows: list[dict[str, object]] = []
        for raw, count in batch.items():
            project_id, hour, category, outcome, reason = cast("OutcomeKey", orjson.loads(raw))
            rows.append(
                {
                    "project_id": project_id,
                    "bucket": datetime.fromisoformat(hour),
                    "category": category,
                    "outcome": outcome,
                    "reason": reason,
                    "count": int(count),
                }
            )

        async with self._database.transaction() as session:
            await OutcomeRepository(session).upsert_many(rows)
        await self._redis.delete(processing)

    async def organization_stats(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
    ) -> list[tuple[datetime, str, str, str, int]]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            organization_id = organization.organization.id
        async with self._database.analytics_session() as session:
            return await OutcomeRepository(session).list_for_organization(
                project_scope(user, organization_id)
            )

    async def project_stats(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> list[Outcome]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            project_id = project.id
        async with self._database.analytics_session() as session:
            return await OutcomeRepository(session).list_for_project(project_id)
