import asyncio
import socket
import ssl
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Literal
from uuid import uuid4

import httpx

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.network import ensure_public_url
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.telemetry.models import CheckIn, UptimeMonitor, UptimeMonitorOptions
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.schemas import (
    UptimeCheckOut,
    UptimeFailureReason,
    UptimeHistoryOut,
    UptimeMonitorIn,
    UptimeMonitorOut,
    UptimePeriod,
)

_OPTIONS = {"expected_statuses", "max_latency_ms"}
_PERIODS: dict[UptimePeriod, timedelta] = {
    "24h": timedelta(days=1),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


@dataclass(frozen=True, slots=True)
class ProbeResult:
    status: Literal["ok", "error", "unknown"]
    duration_ms: int | None
    reason: UptimeFailureReason | None = None
    http_status: int | None = None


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
        return [self._monitor_out(monitor, options) for monitor, options in rows]

    async def history(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        monitor_id: int,
        period: UptimePeriod,
        limit: int,
    ) -> UptimeHistoryOut:
        now = datetime.now(UTC)
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, organization_ref, project_ref)
            repository = TelemetryRepository(session)
            if not await repository.uptime_monitor_exists(project.id, monitor_id):
                raise not_found()
            rows = await repository.uptime_history(
                project.id, monitor_id, now - _PERIODS[period], now, limit
            )
        totals = rows[0] if rows else None
        total = totals["total_checks"] if totals is not None else 0
        ok = totals["successful_checks"] if totals is not None else 0
        failed = totals["failed_checks"] if totals is not None else 0
        return UptimeHistoryOut(
            total_checks=total,
            successful_checks=ok,
            failed_checks=failed,
            unknown_checks=total - ok - failed,
            availability_percent=100 * ok / (ok + failed) if ok + failed else None,
            average_latency_ms=totals["average_latency_ms"] if totals is not None else None,
            checks=[UptimeCheckOut.model_validate(row) for row in rows],
        )

    async def create(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        body: UptimeMonitorIn,
    ) -> UptimeMonitorOut:
        async with self._database.session() as session:
            await ProjectAccess(session).require(user, organization_ref, project_ref, write=True)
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
                timeout_seconds=body.timeout_seconds,
                expected_status=body.expected_status,
                is_active=body.is_active,
            )
            repository = TelemetryRepository(session)
            await repository.create_monitor(monitor)
            options = await repository.update_monitor_options(
                monitor.id, body.model_dump(include=_OPTIONS, exclude_none=True)
            )
        return self._monitor_out(monitor, options)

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
            values = body.model_dump(exclude={"slug"} | _OPTIONS)
            values["interval_seconds"] = max(30, body.interval_seconds)
            repository = TelemetryRepository(session)
            monitor = await repository.update_monitor(project.id, monitor_id, body.slug, values)
            if monitor is None:
                raise not_found()
            options = await repository.update_monitor_options(
                monitor.id, body.model_dump(include=_OPTIONS, exclude_unset=True)
            )
        return self._monitor_out(monitor, options)

    @staticmethod
    def _monitor_out(
        monitor: UptimeMonitor, options: UptimeMonitorOptions | None
    ) -> UptimeMonitorOut:
        return UptimeMonitorOut.model_validate(monitor).model_copy(
            update={
                "expected_statuses": options.expected_statuses if options else None,
                "max_latency_ms": options.max_latency_ms if options else None,
            }
        )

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
            after = monitors[-1][0].id
            due = [(monitor, options) for monitor, options in monitors if self._due(monitor, now)]
            width = 1 if self._settings.lite else 8
            for offset in range(0, len(due), width):
                await asyncio.gather(
                    *(
                        self._check(monitor, datetime.now(UTC), options)
                        for monitor, options in due[offset : offset + width]
                    )
                )

    @staticmethod
    def _due(monitor: UptimeMonitor, now: datetime) -> bool:
        last = monitor.last_checked_at
        if last is None:
            return True
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        return last + timedelta(seconds=monitor.interval_seconds) <= now

    async def _check(
        self,
        monitor: UptimeMonitor,
        now: datetime,
        options: UptimeMonitorOptions | None = None,
    ) -> None:
        expected = (options.expected_statuses if options else None) or [monitor.expected_status]
        max_latency = options.max_latency_ms if options else None
        attempts = 1
        result = await self._probe(monitor, expected, max_latency)
        if result.status == "error":
            # Confirm a transient target failure without waiting another monitor interval.
            await asyncio.sleep(0.25)
            attempts += 1
            result = await self._probe(monitor, expected, max_latency)
        async with self._database.transaction() as session:
            recorded = await TelemetryRepository(session).record_monitor_check(
                monitor,
                CheckIn(
                    id=uuid4(),
                    project_id=monitor.project_id,
                    monitor_slug=monitor.slug,
                    status=result.status,
                    duration_ms=result.duration_ms,
                    timestamp=now,
                    payload={},
                    received_at=datetime.now(UTC),
                ),
                options,
                reason=result.reason,
                http_status=result.http_status,
                attempts=attempts,
            )
            if not recorded:
                await session.rollback()

    async def _probe(
        self, monitor: UptimeMonitor, expected: Sequence[int], max_latency: int | None
    ) -> ProbeResult:
        started: float | None = None
        timeout = monitor.timeout_seconds
        try:
            async with asyncio.timeout(timeout):
                await self._check_url(monitor.url)
                started = time.perf_counter()
                async with self._http.stream(
                    "GET",
                    monitor.url,
                    timeout=httpx.Timeout(timeout, pool=min(1, timeout / 2)),
                    follow_redirects=False,
                ) as response:
                    http_status = response.status_code
                    duration = ceil((time.perf_counter() - started) * 1000)
                    if http_status not in expected:
                        return ProbeResult("error", duration, "unexpected_status", http_status)
                    if max_latency is not None and duration > max_latency:
                        return ProbeResult("error", duration, "latency_exceeded", http_status)
                    return ProbeResult("ok", duration, http_status=http_status)
        except DomainError as exc:
            cause = exc.__cause__
            return _preflight_failure(cause.__cause__ if cause else None)
        except httpx.InvalidURL:
            return ProbeResult("unknown", None, "unsafe_url")
        except (TimeoutError, httpx.RequestError) as exc:
            return _request_failure(exc, started)

    async def _check_url(self, url: str) -> None:
        try:
            parsed = httpx.URL(url)
            if parsed.userinfo or (parsed.port is not None and not 1 <= parsed.port <= 65535):
                raise ValueError
            await ensure_public_url(
                str(parsed), allow_private=self._settings.ALLOW_PRIVATE_WEBHOOKS
            )
        except (ValueError, httpx.InvalidURL) as exc:
            raise DomainError(400, "unsafe_url", "Invalid or disallowed uptime URL") from exc


def _preflight_failure(cause: BaseException | None) -> ProbeResult:
    if isinstance(cause, socket.gaierror):
        if cause.errno in {socket.EAI_NONAME, socket.EAI_NODATA}:
            return ProbeResult("error", None, "dns_failure")
        return ProbeResult("unknown", None, "checker_unavailable")
    return ProbeResult("unknown", None, "unsafe_url")


def _request_failure(exc: TimeoutError | httpx.RequestError, started: float | None) -> ProbeResult:
    if started is None or isinstance(
        exc, (httpx.PoolTimeout, httpx.LocalProtocolError, httpx.ProxyError)
    ):
        return ProbeResult("unknown", None, "checker_unavailable")
    duration = ceil((time.perf_counter() - started) * 1000)
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return ProbeResult("error", duration, "timeout")
    if isinstance(exc, httpx.ConnectError):
        cause = exc.__cause__
        while cause is not None:
            if isinstance(cause, ssl.SSLError):
                return ProbeResult("error", duration, "tls_failure")
            cause = cause.__cause__
        return ProbeResult("error", duration, "connection_failure")
    return ProbeResult("error", duration, "http_error")
