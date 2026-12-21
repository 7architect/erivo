from __future__ import annotations

from datetime import UTC, datetime, timedelta
from re import fullmatch
from uuid import UUID

from pydantic import JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.cron.models import CronMonitor, CronRun
from erivo.domains.cron.repository import CronRepository
from erivo.domains.cron.schedule import CronConfig, utc
from erivo.domains.cron.schemas import (
    DEFAULT_ENVIRONMENT,
    ENVIRONMENT_PATTERN,
    SLUG_PATTERN,
    CronMonitorIn,
    CronMonitorOut,
    CronRunOut,
)
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.telemetry.models import CheckIn


class CronService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list(self, user: AuthenticatedUser, org: str, project: str) -> list[CronMonitorOut]:
        async with self._database.session() as session:
            row = await ProjectAccess(session).require(user, org, project)
            monitors = await CronRepository(session).list(row.id)
        return [CronMonitorOut.model_validate(monitor) for monitor in monitors]

    async def get(
        self, user: AuthenticatedUser, org: str, project: str, monitor_id: int
    ) -> CronMonitorOut:
        async with self._database.session() as session:
            row = await ProjectAccess(session).require(user, org, project)
            monitor = await CronRepository(session).get(monitor_id, row.id)
            if monitor is None:
                raise not_found()
        return CronMonitorOut.model_validate(monitor)

    async def create(
        self, user: AuthenticatedUser, org: str, project: str, body: CronMonitorIn
    ) -> CronMonitorOut:
        async with self._database.transaction() as session:
            row = await ProjectAccess(session).require(user, org, project, write=True)
            monitor = CronMonitor(
                project_id=row.id,
                slug=body.slug,
                name=body.name,
                environment=body.environment,
                is_active=body.is_active,
                config_source="manual",
            )
            self._configure(monitor, body.config, datetime.now(UTC))
            await CronRepository(session).create(monitor)
        return CronMonitorOut.model_validate(monitor)

    async def update(
        self, user: AuthenticatedUser, org: str, project: str, monitor_id: int, body: CronMonitorIn
    ) -> CronMonitorOut:
        async with self._database.transaction() as session:
            row = await ProjectAccess(session).require(user, org, project, write=True)
            monitor = await CronRepository(session).get(monitor_id, row.id, lock=True)
            if monitor is None:
                raise not_found()
            if (monitor.slug, monitor.environment) != (body.slug, body.environment):
                raise DomainError(
                    422, "immutable_monitor_identity", "Slug and environment cannot change"
                )
            active_changed = monitor.is_active != body.is_active
            monitor.name, monitor.is_active, monitor.config_source = (
                body.name,
                body.is_active,
                "manual",
            )
            now = datetime.now(UTC)
            if active_changed:
                # A run started before this pause/resume must not change the new health state.
                monitor.last_result_at = now
            self._configure(monitor, body.config, now, reset=active_changed)
        return CronMonitorOut.model_validate(monitor)

    async def delete(
        self, user: AuthenticatedUser, org: str, project: str, monitor_id: int
    ) -> None:
        async with self._database.transaction() as session:
            row = await ProjectAccess(session).require(user, org, project, write=True)
            repo = CronRepository(session)
            monitor = await repo.get(monitor_id, row.id, lock=True)
            if monitor is None:
                raise not_found()
            await repo.delete(monitor)

    async def history(
        self,
        user: AuthenticatedUser,
        org: str,
        project: str,
        monitor_id: int,
        limit: int,
        before: int | None,
    ) -> list[CronRunOut]:
        async with self._database.session() as session:
            row = await ProjectAccess(session).require(user, org, project)
            repo = CronRepository(session)
            if await repo.get(monitor_id, row.id) is None:
                raise not_found()
            runs = await repo.history(monitor_id, limit, before)
        return [CronRunOut.model_validate(run) for run in runs]

    @classmethod
    async def record_check_ins(cls, session: AsyncSession, checks: list[CheckIn]) -> None:
        """Use the pipeline transaction, after reserving telemetry receipts."""
        grouped: dict[tuple[int, str, str], list[CheckIn]] = {}
        for check in checks:
            if (environment := cls._sdk_environment(check)) is not None:
                grouped.setdefault((check.project_id, check.monitor_slug, environment), []).append(
                    check
                )
        repo = CronRepository(session)
        for (project_id, slug, environment), items in sorted(grouped.items()):
            monitor = await repo.sdk_monitor(project_id, slug, environment)
            for check in items:
                await cls._record(repo, monitor, check)

    @staticmethod
    def _sdk_environment(check: CheckIn) -> str | None:
        slug = check.payload.get("monitor_slug")
        environment = check.payload.get("environment")
        if (
            check.status not in ("in_progress", "ok", "error")
            or not isinstance(slug, str)
            or slug != check.monitor_slug
            or not fullmatch(SLUG_PATTERN, slug)
        ):
            return None
        try:
            UUID(str(check.payload.get("check_in_id")))
        except ValueError:
            return None
        if environment in (None, ""):
            return DEFAULT_ENVIRONMENT
        return (
            environment
            if isinstance(environment, str) and fullmatch(ENVIRONMENT_PATTERN, environment)
            else None
        )

    @classmethod
    async def _record(cls, repo: CronRepository, monitor: CronMonitor, check: CheckIn) -> None:
        now = utc(check.received_at)
        run = await repo.run(monitor.id, check.id)
        if run is not None and (run.status != "in_progress" or check.status == "in_progress"):
            return
        raw_config: JsonValue = check.payload.get("monitor_config")
        if (
            isinstance(raw_config, dict)
            and monitor.config_source == "sdk"
            and (monitor.config_received_at is None or now >= utc(monitor.config_received_at))
        ):
            try:
                config = CronConfig.model_validate(
                    {
                        key: value
                        for key, value in raw_config.items()
                        if value is not None and not (key == "timezone" and value == "")
                    }
                )
            except ValidationError:
                # Invalid SDK config does not replace a valid schedule.
                pass
            else:
                cls._configure(monitor, config, now)
                monitor.config_received_at = now

        if monitor.last_check_in_at is None or now > utc(monitor.last_check_in_at):
            monitor.last_check_in_at = now
        config = CronConfig.model_validate(monitor.config) if monitor.config is not None else None
        if run is None:
            expected = await cls._claim_schedule(repo, monitor, config, now)
            run = CronRun(
                monitor_id=monitor.id,
                check_in_id=check.id,
                started_at=now,
                expected_at=expected,
                status="in_progress",
            )
            repo.add_run(run)
            if check.status == "in_progress":
                run.timeout_at = now + timedelta(minutes=config.max_runtime if config else 30)
        if run.timeout_at is not None and utc(run.timeout_at) <= now:
            await cls._finish(repo, monitor, config, run, "timeout", utc(run.timeout_at))
        elif check.status != "in_progress":
            run.duration_ms = check.duration_ms
            await cls._finish(
                repo, monitor, config, run, check.status, max(now, utc(run.started_at))
            )

    async def check_due(self) -> None:
        now = datetime.now(UTC)
        after = 0
        while True:
            async with self._database.session() as session:
                due = await CronRepository(session).due(now, after)
            if not due:
                return
            after = due[-1][0]
            for monitor_id, project_id in due:
                async with self._database.transaction() as session:
                    # Match the pipeline's project → monitor lock order (outbox has a project FK).
                    if not await ProjectRepository(session).lock_many([project_id]):
                        continue
                    repo = CronRepository(session)
                    monitor = await repo.get(monitor_id, project_id, lock=True)
                    if monitor is not None:
                        await self._expire(repo, monitor, now)

    @classmethod
    async def _expire(cls, repo: CronRepository, monitor: CronMonitor, now: datetime) -> None:
        config = CronConfig.model_validate(monitor.config) if monitor.config is not None else None
        for run in await repo.timed_out(monitor.id, now):
            if run.timeout_at is not None:
                await cls._finish(repo, monitor, config, run, "timeout", utc(run.timeout_at))
        if config is not None and monitor.missed_at is not None and utc(monitor.missed_at) <= now:
            await cls._miss(repo, monitor, config, now)

    @staticmethod
    def _configure(
        monitor: CronMonitor, config: CronConfig | None, now: datetime, *, reset: bool = False
    ) -> None:
        values = config.model_dump() if config is not None else None
        if not reset and values == monitor.config:
            return
        monitor.config = values
        monitor.streak = 0
        monitor.schedule_anchor_at = now if config is not None and monitor.is_active else None
        monitor.next_check_in_at = monitor.missed_at = None
        if config is not None and monitor.is_active:
            CronService._advance(monitor, config, now)

    @staticmethod
    def _advance(monitor: CronMonitor, config: CronConfig, after: datetime) -> None:
        expected = config.next_after(monitor.schedule_anchor_at or after, after)
        monitor.next_check_in_at = expected
        monitor.missed_at = expected + timedelta(minutes=config.checkin_margin)

    @classmethod
    async def _claim_schedule(
        cls, repo: CronRepository, monitor: CronMonitor, config: CronConfig | None, now: datetime
    ) -> datetime | None:
        if config is None or monitor.next_check_in_at is None:
            return None
        if monitor.missed_at is not None and utc(monitor.missed_at) < now:
            await cls._miss(repo, monitor, config, now)
        expected = utc(monitor.next_check_in_at)
        if expected > now + timedelta(seconds=min(30, 60 * config.checkin_margin)):
            return None
        cls._advance(monitor, config, expected)
        return expected

    @classmethod
    async def _miss(
        cls, repo: CronRepository, monitor: CronMonitor, config: CronConfig, now: datetime
    ) -> None:
        if monitor.next_check_in_at is None or monitor.missed_at is None:
            return
        expected, deadline = utc(monitor.next_check_in_at), utc(monitor.missed_at)
        run = CronRun(monitor_id=monitor.id, started_at=expected, expected_at=expected)
        repo.add_run(run)
        await cls._finish(repo, monitor, config, run, "missed", deadline)
        # Collapse an outage to one missed result, but retain the interval's phase.
        cls._advance(monitor, config, max(expected, now - timedelta(minutes=config.checkin_margin)))

    @staticmethod
    async def _finish(
        repo: CronRepository,
        monitor: CronMonitor,
        config: CronConfig | None,
        run: CronRun,
        status: str,
        now: datetime,
    ) -> None:
        run.status, run.finished_at, run.timeout_at = status, now, None
        started = utc(run.expected_at or run.started_at)
        if not monitor.is_active or (
            monitor.last_result_at is not None and started < utc(monitor.last_result_at)
        ):
            return
        monitor.last_result_at = started
        previous = monitor.status
        if status == "ok":
            streak = max(0, monitor.streak) + 1
            threshold = config.recovery_threshold if config is not None else 1
            monitor.streak = min(streak, threshold)
            if streak >= threshold or previous != "error":
                monitor.status = "ok"
        else:
            streak = min(0, monitor.streak) - 1
            threshold = config.failure_issue_threshold if config is not None else 1
            monitor.streak = max(streak, -threshold)
            if -streak >= threshold:
                monitor.status = "error"
        if monitor.status != previous and (monitor.status == "error" or previous == "error"):
            await repo.alert(monitor, status)
