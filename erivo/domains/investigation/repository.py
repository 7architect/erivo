from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Subquery

from erivo.core.sql import is_sqlite
from erivo.domains.alerts.models import NotificationOutbox
from erivo.domains.events.models import Event
from erivo.domains.investigation.evidence import as_utc
from erivo.domains.investigation.models import InvestigationRun
from erivo.domains.investigation.schemas import Trigger
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.projects.models import Project

RUN_LEASE = timedelta(minutes=2)
MANUAL_COOLDOWN = timedelta(minutes=1)
SAVED_EVENT_LIMIT = 3
OCCURRENCE_LIMIT = 12
MAX_COMPRESSED_BYTES = 2 * 1024 * 1024


class InvestigationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def history(
        self, issue_id: int, limit: int, anchor: int | None, previous: bool
    ) -> list[InvestigationRun]:
        row_id = InvestigationRun.id
        query = select(InvestigationRun).where(InvestigationRun.issue_id == issue_id)
        if anchor is not None:
            query = query.where(row_id > anchor if previous else row_id < anchor)
        query = query.order_by(row_id.asc() if previous else row_id.desc()).limit(limit)
        return list(await self._session.scalars(query))

    async def claim(
        self, issue_id: int, trigger: Trigger, now: datetime
    ) -> tuple[InvestigationRun | None, bool]:
        # Pro: serialize claims on the issue row, not across the provider request.
        issue_query = select(Issue.id).where(Issue.id == issue_id)
        sqlite = is_sqlite(self._session)
        if not sqlite and await self._session.scalar(issue_query.with_for_update()) is None:
            return None, False
        # Lite: the first write takes the SQLite writer lock before inspecting run history.
        await self._session.execute(
            update(InvestigationRun)
            .where(
                InvestigationRun.issue_id == issue_id,
                InvestigationRun.status == "running",
                InvestigationRun.created_at <= now - RUN_LEASE,
            )
            .values(status="interrupted", finished_at=now)
        )
        if sqlite and await self._session.scalar(issue_query) is None:
            return None, False
        latest = await self._session.scalar(
            select(InvestigationRun)
            .where(InvestigationRun.issue_id == issue_id)
            .order_by(InvestigationRun.id.desc())
            .limit(1)
        )
        if latest is not None and (
            trigger == "auto"
            or latest.status == "running"
            or as_utc(latest.created_at) >= now - MANUAL_COOLDOWN
        ):
            return latest, False
        run = InvestigationRun(issue_id=issue_id, trigger=trigger, status="running", created_at=now)
        self._session.add(run)
        await self._session.flush()
        return run, True

    async def finish(
        self, run_id: int, now: datetime, report: dict[str, object] | None
    ) -> InvestigationRun | None:
        return await self._session.scalar(
            update(InvestigationRun)
            .where(InvestigationRun.id == run_id, InvestigationRun.status == "running")
            .values(
                status="completed" if report is not None else "interrupted",
                finished_at=now,
                report=report,
            )
            .returning(InvestigationRun)
        )

    async def issue(self, issue_id: int) -> tuple[Issue, str, int] | None:
        row = (
            await self._session.execute(
                select(Issue, Project.slug, Project.organization_id)
                .join(Project)
                .where(Issue.id == issue_id)
            )
        ).one_or_none()
        return (row[0], row[1], row[2]) if row is not None else None

    async def events(self, issue: Issue) -> list[tuple[UUID, datetime, bytes]]:
        # PostgreSQL Event is partitioned by receipt time; leave old payloads out of this report.
        query = (
            select(Event.event_id, Event.timestamp, Event.payload)
            .where(
                Event.project_id == issue.project_id,
                Event.issue_id == issue.id,
                Event.received_at >= datetime.now(UTC) - timedelta(days=30),
                func.length(Event.payload) <= MAX_COMPRESSED_BYTES,
            )
            .order_by(Event.received_at.desc(), Event.event_id.desc())
            .limit(SAVED_EVENT_LIMIT)
        )
        return [
            (event_id, timestamp, payload)
            for event_id, timestamp, payload in await self._session.execute(query)
        ]

    async def deployments(self, issue: Issue) -> list[tuple[str | None, str | None]]:
        occurrence = IssueOccurrence
        query = (
            select(
                case((func.length(occurrence.environment) <= 160, occurrence.environment)),
                case((func.length(occurrence.release) <= 160, occurrence.release)),
            )
            .where(occurrence.project_id == issue.project_id, occurrence.issue_id == issue.id)
            .order_by(occurrence.timestamp.desc(), occurrence.event_id.desc())
            .limit(OCCURRENCE_LIMIT)
        )
        return [
            (environment, release) for environment, release in await self._session.execute(query)
        ]

    @staticmethod
    def _recent_signals() -> Subquery:
        outbox = NotificationOutbox
        # Use the PK to avoid scanning the whole retained alert outbox on each tick.
        return (
            select(outbox.id, outbox.issue_id, outbox.kind, outbox.created_at)
            .order_by(outbox.id.desc())
            .limit(2048)
            .subquery()
        )

    async def regression(self, issue_id: int) -> datetime | None:
        signals = self._recent_signals()
        return await self._session.scalar(
            select(func.max(signals.c.created_at)).where(
                signals.c.issue_id == issue_id, signals.c.kind == "regression"
            )
        )

    async def due(self, since: datetime, limit: int) -> list[int]:
        signals = self._recent_signals()
        has_run = select(InvestigationRun.id).where(InvestigationRun.issue_id == Issue.id).exists()
        query = (
            select(Issue.id)
            .join(signals, signals.c.issue_id == Issue.id)
            .join(Project, Project.id == Issue.project_id)
            .where(
                signals.c.kind == "new_issue",
                signals.c.created_at >= since,
                Project.is_active.is_(True),
                ~has_run,
            )
            .group_by(Issue.id)
            .order_by(func.min(signals.c.id))
            .limit(limit)
        )
        return list(await self._session.scalars(query))
