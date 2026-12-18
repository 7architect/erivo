from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, null, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.dashboard.models import Dashboard
from erivo.domains.events.models import Event
from erivo.domains.issues.models import Issue
from erivo.domains.outcomes.models import Outcome
from erivo.domains.telemetry.models import LogRecord


class DashboardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_dashboards(self, organization_id: int, user_id: int) -> list[Dashboard]:
        from sqlalchemy import or_

        statement = (
            select(Dashboard)
            .where(
                Dashboard.organization_id == organization_id,
                or_(Dashboard.user_id == user_id, Dashboard.shared.is_(True)),
            )
            .order_by(Dashboard.name)
        )
        return list((await self._session.scalars(statement)).all())

    async def create_dashboard(self, values: dict[str, Any]) -> Dashboard:
        dashboard = Dashboard(**values)
        self._session.add(dashboard)
        await self._session.flush()
        return dashboard

    async def update_dashboard(
        self, organization_id: int, user_id: int, dashboard_id: int, values: dict[str, Any]
    ) -> Dashboard | None:
        statement = (
            update(Dashboard)
            .where(
                Dashboard.id == dashboard_id,
                Dashboard.organization_id == organization_id,
                Dashboard.user_id == user_id,
            )
            .values(**values)
            .returning(Dashboard)
        )
        return await self._session.scalar(statement)

    async def find_dashboard(self, dashboard_id: int) -> Dashboard | None:
        return await self._session.get(Dashboard, dashboard_id)

    async def delete_dashboard(self, dashboard: Dashboard) -> None:
        await self._session.delete(dashboard)
        await self._session.flush()

    async def issue_counts(
        self,
        project_ids: Select[tuple[int]],
    ) -> dict[str, int]:
        statement = (
            select(Issue.status, func.count())
            .where(Issue.project_id.in_(project_ids))
            .group_by(Issue.status)
        )
        rows = (await self._session.execute(statement)).all()
        return {str(status): int(count) for status, count in rows}

    async def event_count(
        self,
        project_ids: Select[tuple[int]],
        since: datetime,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(Event)
            .where(
                Event.project_id.in_(project_ids),
                Event.received_at >= since,
            )
        )
        return int(await self._session.scalar(statement) or 0)

    async def log_count(
        self,
        project_ids: Select[tuple[int]],
        since: datetime,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(LogRecord)
            .where(
                LogRecord.project_id.in_(project_ids),
                LogRecord.timestamp >= since,
            )
        )
        return int(await self._session.scalar(statement) or 0)

    async def outcome_counts(
        self,
        project_ids: Select[tuple[int]],
        since: datetime,
        until: datetime,
        *,
        by_bucket: bool,
    ) -> list[tuple[datetime | None, str, int]]:
        bucket = Outcome.bucket if by_bucket else null()
        statement = (
            select(bucket, Outcome.outcome, func.sum(Outcome.count))
            .where(
                Outcome.project_id.in_(project_ids),
                Outcome.bucket >= since,
                Outcome.bucket <= until,
            )
            .group_by(Outcome.outcome)
        )
        if by_bucket:
            statement = statement.group_by(Outcome.bucket)
        rows = (await self._session.execute(statement)).all()
        return [(bucket, str(outcome), int(count)) for bucket, outcome, count in rows]
