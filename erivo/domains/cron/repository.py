from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import for_update, insert_for, is_sqlite
from erivo.domains.alerts.repository import AlertRepository
from erivo.domains.cron.models import CronMonitor, CronRun


class CronRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, project_id: int) -> list[CronMonitor]:
        rows = await self._session.scalars(
            select(CronMonitor)
            .where(CronMonitor.project_id == project_id)
            .order_by(CronMonitor.slug, CronMonitor.environment)
        )
        return list(rows)

    async def get(
        self, monitor_id: int, project_id: int | None = None, *, lock: bool = False
    ) -> CronMonitor | None:
        conditions = [CronMonitor.id == monitor_id]
        if project_id is not None:
            conditions.append(CronMonitor.project_id == project_id)
        if lock and is_sqlite(self._session):
            # SQLite has no FOR UPDATE. Acquire the write lock before reading state.
            return await self._session.scalar(
                update(CronMonitor)
                .where(*conditions)
                .values(id=CronMonitor.id)
                .returning(CronMonitor)
            )
        query = select(CronMonitor).where(*conditions)
        return await self._session.scalar(for_update(query, self._session) if lock else query)

    async def sdk_monitor(self, project_id: int, slug: str, environment: str) -> CronMonitor:
        identity = [CronMonitor.project_id, CronMonitor.slug, CronMonitor.environment]
        await self._session.execute(
            insert_for(self._session, CronMonitor)
            .values(
                project_id=project_id,
                slug=slug,
                environment=environment,
                name=slug,
                config_source="sdk",
            )
            .on_conflict_do_nothing(index_elements=identity)
        )
        query = select(CronMonitor).where(
            CronMonitor.project_id == project_id,
            CronMonitor.slug == slug,
            CronMonitor.environment == environment,
        )
        return (await self._session.scalars(for_update(query, self._session))).one()

    async def create(self, monitor: CronMonitor) -> None:
        self._session.add(monitor)
        await self._session.flush()

    async def delete(self, monitor: CronMonitor) -> None:
        await self._session.delete(monitor)

    async def history(self, monitor_id: int, limit: int, before: int | None) -> list[CronRun]:
        query = select(CronRun).where(CronRun.monitor_id == monitor_id)
        if before is not None:
            query = query.where(CronRun.id < before)
        return list(await self._session.scalars(query.order_by(CronRun.id.desc()).limit(limit)))

    async def run(self, monitor_id: int, check_in_id: UUID) -> CronRun | None:
        return await self._session.scalar(
            select(CronRun).where(
                CronRun.monitor_id == monitor_id, CronRun.check_in_id == check_in_id
            )
        )

    def add_run(self, run: CronRun) -> None:
        self._session.add(run)

    async def alert(self, monitor: CronMonitor, reason: str) -> None:
        await AlertRepository(self._session).queue_cron_transition(
            monitor.project_id,
            monitor.id,
            monitor.slug,
            monitor.name,
            monitor.environment,
            "recovered" if monitor.status == "ok" else "failed",
            reason,
        )

    async def due(self, now: datetime, after: int) -> list[tuple[int, int]]:
        query = (
            select(CronMonitor.id)
            .where(CronMonitor.missed_at <= now, CronMonitor.id > after)
            .union(
                select(CronRun.monitor_id).where(
                    CronRun.timeout_at <= now, CronRun.monitor_id > after
                )
            )
        )
        due = query.subquery()
        statement = (
            select(CronMonitor.id, CronMonitor.project_id)
            .join(due, due.c.id == CronMonitor.id)
            .order_by(CronMonitor.id)
            .limit(100)
        )
        return [
            (monitor_id, project_id)
            for monitor_id, project_id in (await self._session.execute(statement))
        ]

    async def timed_out(self, monitor_id: int, now: datetime) -> list[CronRun]:
        return list(
            await self._session.scalars(
                select(CronRun)
                .where(CronRun.monitor_id == monitor_id, CronRun.timeout_at <= now)
                .order_by(CronRun.started_at, CronRun.id)
            )
        )
