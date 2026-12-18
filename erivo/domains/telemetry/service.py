import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from erivo.api.errors import DomainError, not_found
from erivo.api.pagination import Cursor, decode, encode
from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.visibility import project_scope
from erivo.domains.telemetry.detectors import detect_performance_insights
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    Transaction,
    UserReport,
)
from erivo.domains.telemetry.replay_dom import sanitize_events
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.schemas import (
    MetricPointOut,
    MetricSummaryItemOut,
    ProfileOut,
    ProfileSummaryOut,
    ReplayDetailOut,
    ReplaySegmentOut,
    ReplaySummaryOut,
    TraceDetailOut,
    TraceScope,
    TraceTransactionOut,
    TransactionDetailOut,
)
from erivo.domains.telemetry.statistics import StatisticsRepository


@dataclass(frozen=True, slots=True)
class TelemetryPage[T]:
    items: list[T]
    previous: str | None
    next: str | None


class TelemetryService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def transactions(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        limit: int = 100,
        period: str | None = None,
        name: str | None = None,
        cursor: str | None = None,
    ) -> TelemetryPage[Transaction]:
        since = _since(period)
        marker = _time_cursor(cursor)
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await TelemetryRepository(session).transactions(
                project.id, limit + 1, since, name, marker
            )
        return _time_page(rows, limit, marker, lambda row: (row.started_at, row.id))

    async def transaction(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        transaction_id: UUID,
    ) -> TransactionDetailOut | None:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            row = await TelemetryRepository(session).transaction(project.id, transaction_id)
        if row is None:
            return None
        detail = TransactionDetailOut.model_validate(row)
        detail.insights = await asyncio.to_thread(detect_performance_insights, row.spans)
        return detail

    async def trace(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        trace_id: UUID,
        scope: TraceScope = "project",
    ) -> TraceDetailOut:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await TelemetryRepository(session).trace(
                project.organization_id,
                trace_id,
                project_id=None if scope == "organization" else project.id,
                project_ids=project_scope(user, project.organization_id),
            )
        if not rows:
            raise not_found()

        transactions: list[TraceTransactionOut] = []
        earliest: datetime = rows[0]["started_at"]
        latest = earliest
        for row in rows:
            transaction = TraceTransactionOut.model_validate(row)
            transactions.append(transaction)
            started = transaction.started_at
            finished: datetime | None = row["finished_at"]
            if finished is None:
                finished = started + timedelta(milliseconds=transaction.duration_ms or 0)
            latest = max(latest, started, finished)
        return TraceDetailOut(
            trace_id=trace_id,
            transaction_count=len(transactions),
            total_duration_ms=(latest - earliest) // timedelta(milliseconds=1),
            transactions=transactions,
        )

    async def transaction_summary(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        period: str = "24h",
        release: str | None = None,
        environment: str | None = None,
    ) -> dict[str, object]:
        since = datetime.now(UTC) - timedelta(seconds=_period_seconds(period))
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            stats = StatisticsRepository(session)
            overall = await stats.transactions(
                since, project_id=project.id, release=release, environment=environment
            )
            breakdown = await stats.transactions(
                since,
                project_id=project.id,
                release=release,
                environment=environment,
                group_names=True,
            )
            return overall | breakdown

    async def replays(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        limit: int = 50,
        period: str | None = None,
        query: str | None = None,
        cursor: str | None = None,
    ) -> TelemetryPage[ReplaySummaryOut]:
        marker = _time_cursor(cursor)
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await TelemetryRepository(session).replays(
                project.id, limit + 1, _since(period), query, marker
            )
        result = [
            ReplaySummaryOut(
                replay_id=replay_id,
                first_seen=first,
                last_seen=last,
                segment_count=count,
            )
            for replay_id, first, last, count in rows
        ]
        return _time_page(result, limit, marker, lambda row: (row.last_seen, row.replay_id))

    async def replay(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        replay_id: UUID,
        after_segment: int | None = None,
    ) -> ReplayDetailOut:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            repo = TelemetryRepository(session)
            rows, next_segment = await repo.replay_segments(project.id, replay_id, after_segment)
            # A cursor past the last page is empty, but an unknown replay is still 404.
            if not rows and (
                after_segment is None or not await repo.has_replay(project.id, replay_id)
            ):
                raise not_found()
        return ReplayDetailOut(
            replay_id=replay_id,
            segments=[
                ReplaySegmentOut(
                    kind=row.kind,
                    segment_id=row.segment_id,
                    timestamp=row.timestamp,
                    payload=(
                        await asyncio.to_thread(_safe_playback, row.payload)
                        if row.kind == "recording"
                        else row.payload
                    ),
                )
                for row in rows
            ],
            next_segment=next_segment,
        )

    async def profiles(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        limit: int = 50,
        period: str | None = None,
        query: str | None = None,
        cursor: str | None = None,
        profiler_id: UUID | None = None,
    ) -> TelemetryPage[ProfileSummaryOut]:
        marker = _time_cursor(cursor)
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await TelemetryRepository(session).profiles(
                project.id, limit + 1, _since(period), query, marker, profiler_id
            )
        result = [
            ProfileSummaryOut.model_validate(
                dict(row)
                | {
                    "profiler_id": _profile_uuid(row["profiler_id"]),
                    "chunk_id": _profile_uuid(row["chunk_id"]),
                }
            )
            for row in rows
        ]
        return _time_page(result, limit, marker, lambda row: (row.timestamp, row.id))

    async def profile(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        profile_id: UUID,
    ) -> ProfileOut:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            row = await TelemetryRepository(session).profile(project.id, profile_id)
        if row is None:
            raise not_found()
        profile = ProfileOut.model_validate(row)
        profile.profiler_id = _profile_uuid(row.payload.get("profiler_id"))
        profile.chunk_id = _profile_uuid(row.payload.get("chunk_id"))
        return profile

    async def metrics(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        period: str = "24h",
        name: str | None = None,
        limit: int = 500,
        metric_type: str | None = None,
        unit: str | None = None,
    ) -> list[MetricPointOut]:
        since = datetime.now(UTC) - timedelta(seconds=_period_seconds(period))
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            rows = await TelemetryRepository(session).metrics(
                project.id, since, name, limit, metric_type, unit
            )
        return [MetricPointOut.model_validate(row) for row in rows]

    async def metric_summary(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        period: str = "24h",
    ) -> list[MetricSummaryItemOut]:
        since = datetime.now(UTC) - timedelta(seconds=_period_seconds(period))
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            return await StatisticsRepository(session).metrics(project.id, since)

    async def logs(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str | None,
        level: str | None,
        limit: int = 100,
        query: str | None = None,
        period: str | None = None,
        cursor: str | None = None,
        trace_id: UUID | None = None,
    ) -> TelemetryPage[LogRecord]:
        since = _since(period)
        marker = _time_cursor(cursor)
        async with self._database.session() as session:
            project_id = None
            if project_ref:
                project = await ProjectAccess(session).require(
                    user,
                    organization_ref,
                    project_ref,
                )
                organization_id = project.organization_id
                project_id = project.id
            else:
                organization = await OrganizationAccess(session).require(user, organization_ref)
                organization_id = organization.organization.id
            rows = await TelemetryRepository(session).logs(
                organization_id,
                project_id,
                limit + 1,
                level,
                query,
                since,
                marker,
                trace_id,
                project_ids=project_scope(user, organization_id),
            )
        return _time_page(rows, limit, marker, lambda row: (row.timestamp, row.id))

    async def check_ins(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        monitor_slug: str | None,
        limit: int = 100,
        project_ref: str | None = None,
        kind: str | None = None,
    ) -> list[CheckIn]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
            )
            project = (
                await ProjectAccess(session).require(user, organization_ref, project_ref)
                if project_ref
                else None
            )
            return await TelemetryRepository(session).check_ins(
                organization.organization.id,
                limit,
                monitor_slug,
                project.id if project else None,
                kind,
                project_ids=project_scope(user, organization.organization.id),
            )

    async def user_reports(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None,
        limit: int = 100,
    ) -> list[UserReport]:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, organization_ref)
            return await TelemetryRepository(session).user_reports_for_issue(
                issue_id,
                limit,
            )


def _since(period: str | None) -> datetime | None:
    return datetime.now(UTC) - timedelta(seconds=_period_seconds(period)) if period else None


def _time_cursor(cursor: str | None) -> Cursor[datetime] | None:
    marker = decode(cursor, datetime.fromisoformat) if cursor else None
    if marker and not 0 <= marker.identifier < 2**128:
        raise DomainError(400, "invalid_cursor", "Invalid cursor")
    return marker


def _time_page[T](
    rows: list[T],
    limit: int,
    marker: Cursor[datetime] | None,
    position: Callable[[T], tuple[datetime, UUID]],
) -> TelemetryPage[T]:
    extra = len(rows) > limit
    items = rows[:limit]
    reverse = marker is not None and marker.previous
    if reverse:
        items.reverse()
    if not items:
        return TelemetryPage(items, None, None)
    first_at, first_id = position(items[0])
    last_at, last_id = position(items[-1])
    previous = encode(first_at, str(first_id.int), True) if (extra if reverse else marker) else None
    next_cursor = encode(last_at, str(last_id.int)) if (marker if reverse else extra) else None
    return TelemetryPage(items, previous, next_cursor)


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


def _profile_uuid(value: Any) -> UUID | None:
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _safe_playback(payload: dict[str, Any]) -> dict[str, Any]:
    # Old recordings were stored before replay-specific scrubbing. Never return their DOM
    # or unrecognized recording fields directly to the player.
    raw = payload.get("events")
    try:
        events = sanitize_events(cast(list[Any], raw)) if isinstance(raw, list) else []
    except ValueError:
        events = []
    return {"events": events}
