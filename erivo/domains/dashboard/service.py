from collections import Counter
from datetime import UTC, datetime, timedelta
from math import ceil

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.dashboard.repository import DashboardRepository
from erivo.domains.dashboard.schemas import (
    DashboardConfigOut,
    DashboardIn,
    DashboardIngestionPoint,
    DashboardIngestionSeries,
    DashboardIssueCounts,
    DashboardOut,
    DashboardOutcomeOut,
    DashboardTransactionStats,
)
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.visibility import project_scope
from erivo.domains.telemetry.statistics import StatisticsRepository


class DashboardService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_dashboards(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
    ) -> list[DashboardConfigOut]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            rows = await DashboardRepository(session).list_dashboards(
                organization.organization.id,
                user.id,
            )
            slugs = set(
                await session.scalars(
                    project_scope(user, organization.organization.id).with_only_columns(
                        Project.slug
                    )
                )
            )
        return [
            DashboardConfigOut.model_validate(row)
            for row in rows
            if all(
                not widget.get("project_slug") or widget["project_slug"] in slugs
                for widget in row.widgets
            )
        ]

    async def create_dashboard(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        body: DashboardIn,
    ) -> DashboardConfigOut:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            for slug in {widget.project_slug for widget in body.widgets if widget.project_slug}:
                await ProjectAccess(session).require(user, organization_ref, slug)
            row = await DashboardRepository(session).create_dashboard(
                {
                    "organization_id": organization.organization.id,
                    "user_id": user.id,
                    "name": body.name,
                    "widgets": [widget.model_dump() for widget in body.widgets],
                    "shared": body.shared,
                }
            )
        return DashboardConfigOut.model_validate(row)

    async def update_dashboard(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        dashboard_id: int,
        body: DashboardIn,
    ) -> DashboardConfigOut:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            for slug in {widget.project_slug for widget in body.widgets if widget.project_slug}:
                await ProjectAccess(session).require(user, organization_ref, slug)
            row = await DashboardRepository(session).update_dashboard(
                organization.organization.id, user.id, dashboard_id, body.model_dump()
            )
            if row is None:
                raise not_found()
        return DashboardConfigOut.model_validate(row)

    async def delete_dashboard(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        dashboard_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            row = await DashboardRepository(session).find_dashboard(dashboard_id)
            if (
                row is None
                or row.organization_id != organization.organization.id
                or row.user_id != user.id
            ):
                raise not_found()
            await DashboardRepository(session).delete_dashboard(row)

    async def summary(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str | None = None,
        period: str = "24h",
        *,
        include_ingestion: bool = False,
    ) -> DashboardOut:
        now = datetime.now(UTC)
        seconds = _period_seconds(period)
        since = now - timedelta(seconds=seconds)
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            project_ids = project_scope(user, organization.organization.id)
            if project_ref:
                project = await ProjectAccess(session).require(
                    user,
                    organization_ref,
                    project_ref,
                )
                project_ids = project_ids.where(Project.id == project.id)
            repository = DashboardRepository(session)
            issue_counts = await repository.issue_counts(project_ids)
            events = await repository.event_count(project_ids, since)
            transactions = await StatisticsRepository(session).transactions(
                since, project_id=None, project_ids=project_ids
            )
            logs = await repository.log_count(project_ids, since)
            outcomes = await repository.outcome_counts(
                project_ids, since, now, by_bucket=include_ingestion
            )
        totals: Counter[str] = Counter()
        for _, outcome, count in outcomes:
            totals[outcome] += count
        return DashboardOut(
            period=period,
            issues=DashboardIssueCounts(
                unresolved=issue_counts.get("unresolved", 0),
                resolved=issue_counts.get("resolved", 0),
                ignored=issue_counts.get("ignored", 0),
            ),
            events=events,
            transactions=DashboardTransactionStats.model_validate(transactions),
            logs=logs,
            outcomes=[
                DashboardOutcomeOut(outcome=outcome, count=count)
                for outcome, count in totals.most_common()
            ],
            ingestion=_ingestion_series(outcomes, since, now, seconds)
            if include_ingestion
            else None,
        )


def _ingestion_series(
    outcomes: list[tuple[datetime | None, str, int]],
    since: datetime,
    now: datetime,
    seconds: int,
) -> DashboardIngestionSeries:
    hour = 3600
    day = 86400
    interval = hour if seconds <= 2 * day else day
    counts: Counter[int] = Counter()
    accepted: Counter[int] = Counter()
    for bucket, outcome, count in outcomes:
        if bucket is None:
            continue
        if bucket.tzinfo is None:
            bucket = bucket.replace(tzinfo=UTC)
        at = int(bucket.timestamp()) // interval * interval
        counts[at] += count
        if outcome == "accepted":
            accepted[at] += count

    # Outcomes are recorded in whole hours. Start with the first included hour.
    first_hour = ceil(since.timestamp() / hour) * hour
    start = first_hour // interval * interval
    end = int(now.timestamp()) // interval * interval
    return DashboardIngestionSeries(
        interval_seconds=interval,
        points=[
            DashboardIngestionPoint(
                bucket=datetime.fromtimestamp(at, UTC), count=counts[at], accepted=accepted[at]
            )
            for at in range(start, end + 1, interval)
        ],
    )


def _period_seconds(value: str) -> int:
    try:
        number = int(value[:-1])
        unit = value[-1]
        seconds = number * {"h": 3600, "d": 86400, "m": 60, "w": 604800}[unit]
        if not 0 < seconds <= 366 * 86400:
            raise ValueError
    except (ValueError, KeyError):
        raise DomainError(400, "invalid_period", "Invalid period") from None
    return seconds
