from dataclasses import dataclass
from datetime import datetime
from itertools import batched
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from erivo.domains.events.models import EventReceipt
from erivo.domains.performance.models import PerformanceCheck, PerformanceRegression
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import Transaction
from erivo.domains.telemetry.statistics import percentile

_STREAMED_SPAN = "erivo.streamed_span"
STREAMED_TRANSACTION_OPS = (
    "http.server",
    "rpc.server",
    "pageload",
    "navigation",
    "ui.load",
    "task",
)


@dataclass(frozen=True, slots=True)
class WindowStats:
    transaction: str
    environment: str | None
    recent: bool
    count: int
    p95_ms: int


class PerformanceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def due_projects(self, scan_slot: datetime) -> list[int]:
        statement = (
            select(Project.id)
            .outerjoin(PerformanceCheck, PerformanceCheck.project_id == Project.id)
            .where(
                or_(
                    PerformanceCheck.scanned_at.is_(None),
                    PerformanceCheck.scanned_at < scan_slot,
                )
            )
            .order_by(Project.id)
        )
        return list(await self._session.scalars(statement))

    async def check(self, project_id: int) -> PerformanceCheck | None:
        return await self._session.get(PerformanceCheck, project_id)

    def add_check(self, project_id: int) -> PerformanceCheck:
        state = PerformanceCheck(project_id=project_id)
        self._session.add(state)
        return state

    async def transactions(
        self,
        project_id: int,
        since: datetime,
        until: datetime,
        after: tuple[datetime, UUID] | None,
    ) -> list[tuple[Transaction, object]]:
        streamed_root = case(
            (
                Transaction.payload["type"].as_string() == _STREAMED_SPAN,
                Transaction.payload["root"],
            ),
            else_=None,
        )
        statement = (
            select(Transaction, streamed_root)
            .options(defer(Transaction.payload, raiseload=True))
            .where(
                Transaction.project_id == project_id,
                Transaction.started_at >= since,
                Transaction.started_at < until,
            )
            .order_by(Transaction.started_at, Transaction.id)
            .limit(32)
        )
        if after is not None:
            statement = statement.where(tuple_(Transaction.started_at, Transaction.id) > after)
        return [(row[0], row[1]) for row in await self._session.execute(statement)]

    async def seen_events(self, project_id: int, event_ids: set[UUID]) -> set[UUID]:
        seen: set[UUID] = set()
        for chunk in batched(event_ids, 500, strict=False):
            statement = select(EventReceipt.event_id).where(
                EventReceipt.project_id == project_id, EventReceipt.event_id.in_(chunk)
            )
            seen.update(await self._session.scalars(statement))
        return seen

    async def window_stats(
        self, project_id: int, baseline_start: datetime, current_start: datetime, end: datetime
    ) -> list[WindowStats]:
        recent = Transaction.started_at >= current_start
        partition = (Transaction.name, Transaction.environment, recent)
        duration = Transaction.duration_ms
        ranked = (
            select(
                Transaction.name,
                Transaction.environment,
                recent.label("recent"),
                duration.label("value"),
                func.count().over(partition_by=partition).label("samples"),
                func.row_number().over(partition_by=partition, order_by=duration).label("position"),
            )
            .where(
                Transaction.project_id == project_id,
                Transaction.started_at >= baseline_start,
                Transaction.started_at < end,
                duration >= 0,
                or_(
                    Transaction.payload["type"].as_string().is_distinct_from(_STREAMED_SPAN),
                    Transaction.op.in_(STREAMED_TRANSACTION_OPS),
                ),
            )
            .subquery()
        )
        rows = ranked.c
        statement = (
            select(rows.name, rows.environment, rows.recent, func.count(), percentile(ranked, 95))
            .group_by(rows.name, rows.environment, rows.recent)
            .having(func.count() >= 20)
        )
        return [WindowStats(*row) for row in await self._session.execute(statement)]

    async def regressions(self, project_id: int, limit: int) -> list[PerformanceRegression]:
        statement = (
            select(PerformanceRegression)
            .where(PerformanceRegression.project_id == project_id)
            .order_by(PerformanceRegression.window_end.desc(), PerformanceRegression.id.desc())
            .limit(limit)
        )
        return list(await self._session.scalars(statement))

    async def active_regressions(self, project_id: int) -> dict[bytes, PerformanceRegression]:
        statement = select(PerformanceRegression).where(
            PerformanceRegression.project_id == project_id,
            PerformanceRegression.recovered_at.is_(None),
        )
        return {row.fingerprint: row for row in await self._session.scalars(statement)}

    def save_regression(self, values: dict[str, Any]) -> None:
        self._session.add(PerformanceRegression(**values))

    async def regression(self, project_id: int, regression_id: int) -> PerformanceRegression | None:
        return await self._session.scalar(
            select(PerformanceRegression).where(
                PerformanceRegression.project_id == project_id,
                PerformanceRegression.id == regression_id,
            )
        )
