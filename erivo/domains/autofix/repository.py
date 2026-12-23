from datetime import UTC, datetime
from itertools import batched
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import and_, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import insert_for, is_sqlite
from erivo.domains.autofix.models import AutoFixCluster, AutoFixConfig, AutoFixRun
from erivo.domains.events.models import Event
from erivo.domains.issues.models import Issue
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import ProjectRepository

ENABLED = ("analyze", "suggest", "draft_pr")
ACTIVE = ("queued", "running")


class Signal(NamedTuple):
    project_id: int
    issue_id: int
    trigger: str
    event_id: UUID


class AutoFixRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def project(self, project_id: int) -> Project | None:
        return await self._session.get(Project, project_id)

    async def config(self, project_id: int, *, lock: bool = False) -> AutoFixConfig | None:
        if lock:
            # The parent row exists even before the first PUT creates the config row.
            await ProjectRepository(self._session).lock_many([project_id])
        return await self._session.get(AutoFixConfig, project_id, populate_existing=lock)

    async def config_for_update(self, project_id: int) -> AutoFixConfig:
        config = await self.config(project_id, lock=True)
        if config is None:
            config = AutoFixConfig(project_id=project_id, version=0, options={})
            self._session.add(config)
        return config

    async def revoke(self, project_id: int) -> None:
        """Invalidate existing work in the transaction that changes its authorization."""
        await self._session.execute(
            update(AutoFixRun)
            .where(AutoFixRun.project_id == project_id, AutoFixRun.status.in_(ACTIVE))
            .values(
                status="cancelled",
                reason="configuration_changed",
                state={},
                lease_token=None,
                due_at=None,
                finished_at=datetime.now(UTC),
            )
        )

    async def expire_patches(self, before: datetime) -> None:
        query = (
            select(AutoFixRun)
            .where(
                AutoFixRun.finished_at <= before, AutoFixRun.state["patch"].as_string().is_not(None)
            )
            .limit(100)
        )
        for run in await self._session.scalars(query):
            run.state = {key: value for key, value in run.state.items() if key != "patch"}

    async def history(self, issue_id: int, limit: int = 20) -> list[AutoFixRun]:
        query = (
            select(AutoFixRun)
            .where(AutoFixRun.issue_id == issue_id)
            .order_by(AutoFixRun.id.desc())
            .limit(limit)
        )
        return list(await self._session.scalars(query))

    async def enqueue(self, signals: list[Signal]) -> None:
        # Pipeline already holds the project locks. Never select keys or copy event data.
        if not signals:
            return
        query = select(AutoFixConfig.project_id, AutoFixConfig.version).where(
            AutoFixConfig.project_id.in_({s.project_id for s in signals}),
            AutoFixConfig.mode.in_(ENABLED),
        )
        versions = {project: version for project, version in await self._session.execute(query)}
        now = datetime.now(UTC)
        rows = [
            dict(
                **signal._asdict(),
                config_version=versions[signal.project_id],
                created_at=now,
                due_at=now,
            )
            for signal in signals
            if signal.project_id in versions
        ]
        for batch in batched(rows, 250, strict=False):
            statement = insert_for(self._session, AutoFixRun).values(list(batch))
            await self._session.execute(statement.on_conflict_do_nothing())

    async def manual(self, issue_id: int, project_id: int) -> AutoFixRun | None:
        config = await self.config(project_id, lock=True)
        if config is None or config.mode not in ENABLED:
            return None
        issue = await self._session.scalar(
            select(Issue.id)
            .join(Project)
            .where(
                Issue.project_id == project_id,
                Issue.id == issue_id,
                Project.is_active.is_(True),
                Issue.status == "unresolved",
            )
        )
        if issue is None:
            return None
        current = await self._session.scalar(
            select(AutoFixRun)
            .where(AutoFixRun.issue_id == issue_id, AutoFixRun.status.in_(ACTIVE))
            .with_for_update()
        )
        now = datetime.now(UTC)
        if current is not None:
            if current.config_version == config.version:
                return current
            self.cancel(current, now)
            await self._session.flush()
        event_id = await self._session.scalar(
            select(Event.event_id)
            .where(Event.issue_id == issue_id, Event.project_id == project_id)
            .order_by(Event.received_at.desc(), Event.event_id.desc())
            .limit(1)
        )
        run = AutoFixRun(
            project_id=project_id,
            issue_id=issue_id,
            event_id=event_id,
            config_version=config.version,
            trigger="manual",
            created_at=now,
            due_at=now,
        )
        self._session.add(run)
        await self._session.flush()
        return run

    @staticmethod
    def cancel(run: AutoFixRun, now: datetime) -> None:
        run.status = "cancelled"
        run.reason = "no_longer_eligible"
        run.lease_token = run.due_at = None
        run.finished_at = now
        run.state = {}

    async def current(self, run_id: int) -> AutoFixRun | None:
        return await self._session.get(AutoFixRun, run_id)

    async def _sqlite_writer(self) -> None:
        if is_sqlite(self._session):
            # SQLite ignores FOR UPDATE. Acquire its writer lock before reading state.
            await self._session.execute(
                update(AutoFixRun).where(AutoFixRun.id == 0).values(status=AutoFixRun.status)
            )

    @staticmethod
    def _eligible():
        return and_(
            Project.is_active.is_(True),
            Issue.status == "unresolved",
            Issue.project_id == AutoFixRun.project_id,
            AutoFixConfig.mode.in_(ENABLED),
            AutoFixConfig.version == AutoFixRun.config_version,
        )

    @staticmethod
    def _runs():
        return (
            select(AutoFixRun, AutoFixRepository._eligible().label("eligible"))
            .join(Project, Project.id == AutoFixRun.project_id)
            .join(Issue, Issue.id == AutoFixRun.issue_id)
            .outerjoin(AutoFixConfig, AutoFixConfig.project_id == AutoFixRun.project_id)
        )

    async def due(self, now: datetime, limit: int) -> list[AutoFixRun]:
        await self._sqlite_writer()
        # Rank within each project before taking a bounded batch across projects.
        rank = func.row_number().over(
            partition_by=AutoFixRun.project_id,
            order_by=(
                case(
                    (AutoFixRun.status == "running", 0),
                    (AutoFixRun.trigger == "regression", 1),
                    else_=2,
                ),
                Issue.user_count.desc(),
                AutoFixRun.id,
            ),
        )
        checking = (
            select(AutoFixCluster.project_id)
            .where(
                AutoFixCluster.project_id == AutoFixRun.project_id,
                AutoFixCluster.status == "checking",
            )
            .exists()
        )
        due = (AutoFixRun.status.in_(ACTIVE), AutoFixRun.due_at <= now)
        eligible = self._eligible()
        stale = (
            self._runs()
            .where(*due, eligible.is_not(True))
            .limit(limit)
            .with_for_update(of=AutoFixRun, skip_locked=True)
        )
        for run, _ in await self._session.execute(stale):
            self.cancel(run, now)
        native = and_(
            AutoFixConfig.options["harness"].as_string() == "native",
            AutoFixConfig.options["verification"].as_string() != "runner",
        )
        ordered = select(AutoFixRun.id, rank.label("position")).join(Issue).where(*due).subquery()
        query = (
            self._runs()
            .where(eligible, ~checking | native)
            .join(ordered, ordered.c.id == AutoFixRun.id)
            .where(*due)
            .order_by(ordered.c.position, AutoFixRun.due_at, AutoFixRun.id)
            .limit(limit)
            .with_for_update(of=AutoFixRun, skip_locked=True)
        )
        return list(await self._session.scalars(query))

    async def locked(self, run_id: int, now: datetime) -> AutoFixRun | None:
        await self._sqlite_writer()
        query = (
            self._runs()
            .where(AutoFixRun.id == run_id, AutoFixRun.status == "running", AutoFixRun.due_at > now)
            .with_for_update(of=AutoFixRun)
        )
        row = (await self._session.execute(query)).one_or_none()
        if row is None:
            return None
        if not row[1]:
            self.cancel(row[0], now)
            return None
        return row[0]
