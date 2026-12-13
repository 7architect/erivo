import asyncio
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.network import UnsafeWebhookError, ensure_public_url
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.telemetry.models import CheckIn, UptimeMonitor
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.schemas import UptimeMonitorIn, UptimeMonitorOut


class UptimeService:
    def __init__(
        self,
        database: Database,
        http: httpx.AsyncClient,
        settings: Settings,
    ) -> None:
        self._database = database
        self._http = http
        self._settings = settings

    async def list(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> list[UptimeMonitorOut]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await TelemetryRepository(session).uptime_monitors(project.id)
        return [UptimeMonitorOut.model_validate(row) for row in rows]

    async def create(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        body: UptimeMonitorIn,
    ) -> UptimeMonitorOut:
        await self._check_url(body.url)
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            monitor = UptimeMonitor(
                project_id=project.id,
                slug=body.slug,
                name=body.name,
                url=body.url,
                interval_seconds=max(30, body.interval_seconds),
                timeout_seconds=max(1, body.timeout_seconds),
                expected_status=body.expected_status,
                is_active=body.is_active,
            )
            await TelemetryRepository(session).create_monitor(monitor)
        return UptimeMonitorOut.model_validate(monitor)

    async def update(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        monitor_id: int,
        body: UptimeMonitorIn,
    ) -> UptimeMonitorOut:
        async with self._database.session() as session:
            await ProjectAccess(session).require(user, organization_ref, project_ref, write=True)
        await self._check_url(body.url)
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user, organization_ref, project_ref, write=True
            )
            values = body.model_dump(exclude={"slug"})
            values["interval_seconds"] = max(30, body.interval_seconds)
            values["timeout_seconds"] = max(1, body.timeout_seconds)
            monitor = await TelemetryRepository(session).update_monitor(
                project.id, monitor_id, body.slug, values
            )
            if monitor is None:
                raise not_found()
        return UptimeMonitorOut.model_validate(monitor)

    async def delete(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        monitor_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            await TelemetryRepository(session).delete_monitor(project.id, monitor_id)

    async def check_due(self) -> None:
        now = datetime.now(UTC)
        after = 0
        while True:
            async with self._database.session() as session:
                monitors = await TelemetryRepository(session).uptime_monitors(after=after)
            if not monitors:
                return
            after = monitors[-1].id
            due = [monitor for monitor in monitors if self._due(monitor, now)]
            width = 1 if self._settings.lite else 8
            for offset in range(0, len(due), width):
                await asyncio.gather(*(self._check(m, now) for m in due[offset : offset + width]))

    @staticmethod
    def _due(monitor: UptimeMonitor, now: datetime) -> bool:
        last = monitor.last_checked_at
        if last is None:
            return True
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        return last + timedelta(seconds=monitor.interval_seconds) <= now

    async def _check(self, monitor: UptimeMonitor, now: datetime) -> None:
        started = time.perf_counter()
        status = "error"
        error = None
        try:
            await self._check_url(monitor.url)
            async with self._http.stream(
                "GET",
                monitor.url,
                timeout=monitor.timeout_seconds,
                follow_redirects=False,
            ) as response:
                if response.status_code == monitor.expected_status:
                    status = "ok"
        except Exception as exc:
            error = type(exc).__name__
        duration = int((time.perf_counter() - started) * 1000)
        async with self._database.transaction() as session:
            check = CheckIn(
                id=uuid4(),
                project_id=monitor.project_id,
                monitor_slug=monitor.slug,
                status=status,
                duration_ms=duration,
                timestamp=now,
                payload={"url": monitor.url, "error": error},
                received_at=now,
            )
            await TelemetryRepository(session).record_monitor_check(monitor, check)

    async def _check_url(self, url: str) -> None:
        try:
            await ensure_public_url(
                url,
                allow_private=self._settings.ALLOW_PRIVATE_WEBHOOKS,
            )
        except UnsafeWebhookError as exc:
            raise DomainError(400, "unsafe_url", str(exc)) from exc
