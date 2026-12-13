from datetime import datetime
from typing import Any

from sqlalchemy import func, null, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.dashboard.models import Dashboard
from erivo.domains.events.models import Event
from erivo.domains.issues.models import Issue
from erivo.domains.outcomes.models import Outcome
from erivo.domains.projects.models import Project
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
        organization_id: int,
        project_id: int | None,
    ) -> dict[str, int]:
        statement = (
            select(Issue.status, func.count())
            .join(Project, Project.id == Issue.project_id)
            .where(Project.organization_id == organization_id)
            .group_by(Issue.status)
        )
        if project_id is not None:
            statement = statement.where(Project.id == project_id)
        rows = (await self._session.execute(statement)).all()
        return {str(status): int(count) for status, count in rows}

    async def event_count(
        self,
        organization_id: int,
        project_id: int | None,
        since: datetime,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(Event)
            .join(Project, Project.id == Event.project_id)
            .where(
                Project.organization_id == organization_id,
                Event.received_at >= since,
            )
        )
        if project_id is not None:
            statement = statement.where(Project.id == project_id)
        return int(await self._session.scalar(statement) or 0)

    async def log_count(
        self,
        organization_id: int,
        project_id: int | None,
        since: datetime,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(LogRecord)
            .join(Project, Project.id == LogRecord.project_id)
            .where(
                Project.organization_id == organization_id,
                LogRecord.timestamp >= since,
            )
        )
        if project_id is not None:
            statement = statement.where(Project.id == project_id)
        return int(await self._session.scalar(statement) or 0)

    async def outcome_counts(
        self,
        organization_id: int,
        project_id: int | None,
        since: datetime,
        until: datetime,
        *,
        by_bucket: bool,
    ) -> list[tuple[datetime | None, str, int]]:
        bucket = Outcome.bucket if by_bucket else null()
        statement = (
            select(bucket, Outcome.outcome, func.sum(Outcome.count))
            .join(Project, Project.id == Outcome.project_id)
            .where(
                Project.organization_id == organization_id,
                Outcome.bucket >= since,
                Outcome.bucket <= until,
            )
            .group_by(Outcome.outcome)
        )
        if by_bucket:
            statement = statement.group_by(Outcome.bucket)
        if project_id is not None:
            statement = statement.where(Project.id == project_id)
        rows = (await self._session.execute(statement)).all()
        return [(bucket, str(outcome), int(count)) for bucket, outcome, count in rows]
