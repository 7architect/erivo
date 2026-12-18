from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, String, cast, delete, func, inspect, or_, select, tuple_, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import SQLColumnExpression

from erivo.api.pagination import Cursor
from erivo.core.sql import for_update, insert_for
from erivo.domains.events.models import Event
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.ingest import TelemetryRecord, merge_session
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    ProfileRecord,
    ReplaySegment,
    Session,
    SessionAggregate,
    Transaction,
    UptimeMonitor,
    UserReport,
)
from erivo.domains.telemetry.spans import StreamedSpanRepository


class TelemetryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def uptime_monitors(
        self, project_id: int | None = None, *, after: int = 0
    ) -> list[UptimeMonitor]:
        statement = select(UptimeMonitor).order_by(UptimeMonitor.id)
        if project_id is None:
            statement = statement.where(
                UptimeMonitor.is_active.is_(True), UptimeMonitor.id > after
            ).limit(50)
        else:
            statement = statement.where(UptimeMonitor.project_id == project_id)
        return list((await self._session.scalars(statement)).all())

    async def create_monitor(self, monitor: UptimeMonitor) -> None:
        self._session.add(monitor)
        await self._session.flush()

    async def update_monitor(
        self, project_id: int, monitor_id: int, slug: str, values: dict[str, Any]
    ) -> UptimeMonitor | None:
        statement = (
            update(UptimeMonitor)
            .where(
                UptimeMonitor.project_id == project_id,
                UptimeMonitor.id == monitor_id,
                UptimeMonitor.slug == slug,
            )
            .values(**values)
            .returning(UptimeMonitor)
        )
        return await self._session.scalar(statement)

    async def delete_monitor(self, project_id: int, monitor_id: int) -> None:
        await self._session.execute(
            delete(UptimeMonitor).where(
                UptimeMonitor.project_id == project_id, UptimeMonitor.id == monitor_id
            )
        )

    async def record_monitor_check(self, monitor: UptimeMonitor, check: CheckIn) -> None:
        from erivo.domains.alerts.repository import AlertRepository

        previous_status = monitor.last_status
        statement = (
            update(UptimeMonitor)
            .where(
                UptimeMonitor.id == monitor.id,
                UptimeMonitor.is_active.is_(True),
                UptimeMonitor.url == monitor.url,
                UptimeMonitor.timeout_seconds == monitor.timeout_seconds,
                UptimeMonitor.expected_status == monitor.expected_status,
                UptimeMonitor.last_checked_at == monitor.last_checked_at,
                UptimeMonitor.last_status == previous_status,
                or_(
                    UptimeMonitor.last_checked_at.is_(None),
                    UptimeMonitor.last_checked_at < check.timestamp,
                ),
            )
            .values(last_checked_at=check.timestamp, last_status=check.status)
            .returning(UptimeMonitor.name)
        )
        name = await self._session.scalar(statement)
        if name is None:
            return
        self._session.add(check)
        if check.status == "error" and previous_status != "error":
            status = "down"
        elif check.status == "ok" and previous_status == "error":
            status = "recovered"
        else:
            return
        await AlertRepository(self._session).queue_uptime_transition(
            monitor.project_id, monitor.id, monitor.slug, name, status
        )

    async def save(self, records: list[TelemetryRecord]) -> None:
        grouped: dict[type[TelemetryRecord], list[TelemetryRecord]] = {}
        check_ins: list[CheckIn] = []
        sessions: list[Session] = []
        for record in records:
            if isinstance(record, CheckIn):
                check_ins.append(record)
            elif isinstance(record, Session):
                sessions.append(record)
            else:
                grouped.setdefault(type(record), []).append(record)
        for model, items in grouped.items():
            rows = [_values(item) for item in items]
            if model is Transaction:
                await StreamedSpanRepository(self._session).save_transactions(rows)
                continue
            statement = insert_for(self._session, model)
            if model is LogRecord or model is SessionAggregate:
                # A batch of envelopes can expand past the database's bind parameter limit.
                await self._session.execute(statement.on_conflict_do_nothing(), rows)
            else:
                await self._session.execute(statement.values(rows).on_conflict_do_nothing())
        # Lock identities in the same order across batches, retaining delivery order per key.
        for check in sorted(check_ins, key=lambda row: row.id):
            statement = insert_for(self._session, CheckIn).values(_values(check))
            incoming = statement.excluded
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=[CheckIn.id],
                    set_={
                        "status": incoming.status,
                        "duration_ms": incoming.duration_ms,
                        "timestamp": incoming.timestamp,
                        "payload": incoming.payload,
                        "received_at": incoming.received_at,
                    },
                    where=(
                        (CheckIn.project_id == incoming.project_id)
                        & (CheckIn.monitor_slug == incoming.monitor_slug)
                        & (CheckIn.status == "in_progress")
                        & incoming.status.in_(("ok", "error"))
                    ),
                )
            )
        for incoming_session in sorted(sessions, key=lambda row: (row.project_id, row.sid)):
            await self._save_session(incoming_session)

    async def _save_session(self, incoming: Session) -> None:
        statement = (
            insert_for(self._session, Session)
            .values(_values(incoming))
            .on_conflict_do_nothing()
            .returning(Session.sid)
        )
        if await self._session.scalar(statement) is not None:
            return
        statement = select(Session).where(
            Session.project_id == incoming.project_id, Session.sid == incoming.sid
        )
        current = await self._session.scalar(for_update(statement, self._session))
        if current is None:
            return

        merge_session(current, incoming)

    async def save_metrics(self, rows: list[MetricPoint]) -> None:
        if not rows:
            return
        values = [
            {
                "project_id": row.project_id,
                "timestamp": row.timestamp,
                "metric_type": row.metric_type,
                "name": row.name,
                "value": row.value,
                "unit": row.unit,
                "trace_id": row.trace_id,
                "span_id": row.span_id,
                "attributes": row.attributes,
                "received_at": row.received_at,
            }
            for row in rows
        ]
        await self._session.execute(insert_for(self._session, MetricPoint).values(values))

    async def metrics(
        self,
        project_id: int,
        since: datetime,
        name: str | None,
        limit: int,
        metric_type: str | None = None,
        unit: str | None = None,
    ) -> list[MetricPoint]:
        statement = select(MetricPoint).where(
            MetricPoint.project_id == project_id,
            MetricPoint.timestamp >= since,
        )
        if name:
            statement = statement.where(MetricPoint.name == name)
        if metric_type is not None:
            statement = statement.where(MetricPoint.metric_type == metric_type)
        if unit is not None:
            statement = statement.where(
                MetricPoint.unit == unit if unit else MetricPoint.unit.is_(None)
            )
        statement = statement.order_by(MetricPoint.timestamp.desc(), MetricPoint.id.desc()).limit(
            limit
        )
        return list((await self._session.scalars(statement)).all())

    async def metric_names(self, project_id: int, since: datetime) -> list[str]:
        statement = (
            select(MetricPoint.name)
            .where(MetricPoint.project_id == project_id, MetricPoint.timestamp >= since)
            .distinct()
            .order_by(MetricPoint.name)
        )
        return list((await self._session.scalars(statement)).all())

    async def transactions(
        self,
        project_id: int,
        limit: int,
        since: datetime | None,
        name: str | None,
        cursor: Cursor[datetime] | None,
    ) -> list[Transaction]:
        statement = select(Transaction).where(Transaction.project_id == project_id)
        if since is not None:
            statement = statement.where(Transaction.started_at >= since)
        if name:
            statement = statement.where(Transaction.name == name)
        statement = _chronological(statement, Transaction.started_at, Transaction.id, cursor, limit)
        return list((await self._session.scalars(statement)).all())

    async def trace(
        self, organization_id: int, trace_id: UUID, *, project_id: int | None
    ) -> Sequence[RowMapping]:
        statement = (
            select(
                Transaction.id,
                Transaction.trace_id,
                Transaction.span_id,
                Transaction.parent_span_id,
                Transaction.name,
                Transaction.op,
                Transaction.status,
                Transaction.started_at,
                Transaction.finished_at,
                Transaction.duration_ms,
                Transaction.spans,
                Transaction.tags,
                Project.slug.label("project_slug"),
                Project.name.label("project_name"),
            )
            .join(Project, Project.id == Transaction.project_id)
            .where(Project.organization_id == organization_id, Transaction.trace_id == trace_id)
            .order_by(Transaction.started_at, Transaction.id)
        )
        if project_id is not None:
            statement = statement.where(Transaction.project_id == project_id)
        return (await self._session.execute(statement)).mappings().all()

    async def transaction(self, project_id: int, transaction_id: UUID) -> Transaction | None:
        statement = select(Transaction).where(
            Transaction.project_id == project_id,
            Transaction.id == transaction_id,
        )
        return await self._session.scalar(statement)

    async def replays(
        self,
        project_id: int,
        limit: int,
        since: datetime | None,
        query: str | None,
        cursor: Cursor[datetime] | None,
    ) -> list[tuple[UUID, datetime, datetime, int]]:
        last_seen = func.max(ReplaySegment.timestamp)
        statement = (
            select(
                ReplaySegment.replay_id, func.min(ReplaySegment.timestamp), last_seen, func.count()
            )
            .where(ReplaySegment.project_id == project_id)
            .group_by(ReplaySegment.replay_id)
        )
        if since is not None:
            statement = statement.having(last_seen >= since)
        if query:
            statement = statement.where(
                func.replace(cast(ReplaySegment.replay_id, String), "-", "").icontains(
                    query.replace("-", ""), autoescape=True
                )
            )
        statement = _chronological(
            statement, last_seen, ReplaySegment.replay_id, cursor, limit, grouped=True
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], row[1], row[2], int(row[3])) for row in rows]

    async def replay_segments(
        self,
        project_id: int,
        replay_id: UUID,
    ) -> list[ReplaySegment]:
        statement = (
            select(ReplaySegment)
            .where(
                ReplaySegment.project_id == project_id,
                ReplaySegment.replay_id == replay_id,
            )
            .order_by(ReplaySegment.timestamp, ReplaySegment.segment_id)
        )
        return list((await self._session.scalars(statement)).all())

    async def profiles(
        self,
        project_id: int,
        limit: int,
        since: datetime | None,
        query: str | None,
        cursor: Cursor[datetime] | None,
    ) -> list[ProfileRecord]:
        statement = select(ProfileRecord).where(ProfileRecord.project_id == project_id)
        if since is not None:
            statement = statement.where(ProfileRecord.timestamp >= since)
        if query:
            statement = statement.where(
                or_(
                    func.replace(cast(ProfileRecord.id, String), "-", "").icontains(
                        query.replace("-", ""), autoescape=True
                    ),
                    ProfileRecord.release.icontains(query, autoescape=True),
                    ProfileRecord.environment.icontains(query, autoescape=True),
                    ProfileRecord.platform.icontains(query, autoescape=True),
                )
            )
        statement = _chronological(
            statement, ProfileRecord.timestamp, ProfileRecord.id, cursor, limit
        )
        return list((await self._session.scalars(statement)).all())

    async def profile(self, project_id: int, profile_id: UUID) -> ProfileRecord | None:
        statement = select(ProfileRecord).where(
            ProfileRecord.project_id == project_id,
            ProfileRecord.id == profile_id,
        )
        return await self._session.scalar(statement)

    async def logs(
        self,
        organization_id: int,
        project_id: int | None,
        limit: int,
        level: str | None = None,
        query: str | None = None,
        since: datetime | None = None,
        cursor: Cursor[datetime] | None = None,
        trace_id: UUID | None = None,
    ) -> list[LogRecord]:
        from erivo.domains.projects.models import Project

        statement = (
            select(LogRecord)
            .join(Project, Project.id == LogRecord.project_id)
            .where(Project.organization_id == organization_id)
        )
        if project_id is not None:
            statement = statement.where(LogRecord.project_id == project_id)
        if level:
            statement = statement.where(LogRecord.level == level)
        if query:
            statement = statement.where(LogRecord.body.icontains(query, autoescape=True))
        if since:
            statement = statement.where(LogRecord.timestamp >= since)
        if trace_id is not None:
            statement = statement.where(LogRecord.trace_id == trace_id)
        statement = _chronological(statement, LogRecord.timestamp, LogRecord.id, cursor, limit)
        return list((await self._session.scalars(statement)).all())

    async def check_ins(
        self,
        organization_id: int,
        limit: int,
        monitor_slug: str | None = None,
        project_id: int | None = None,
        kind: str | None = None,
    ) -> list[CheckIn]:
        from erivo.domains.projects.models import Project

        statement = (
            select(CheckIn)
            .join(Project, Project.id == CheckIn.project_id)
            .where(Project.organization_id == organization_id)
        )
        if monitor_slug:
            statement = statement.where(CheckIn.monitor_slug == monitor_slug)
        if project_id is not None:
            statement = statement.where(CheckIn.project_id == project_id)
        if kind:
            url = CheckIn.payload["url"].as_string()
            statement = statement.where(url.is_not(None) if kind == "uptime" else url.is_(None))
        statement = statement.order_by(CheckIn.timestamp.desc()).limit(limit)
        return list((await self._session.scalars(statement)).all())

    async def user_reports_for_issue(self, issue_id: int, limit: int) -> list[UserReport]:
        statement = (
            select(UserReport)
            .join(
                Event,
                (Event.event_id == UserReport.event_id)
                & (Event.project_id == UserReport.project_id),
            )
            .where(Event.issue_id == issue_id)
            .order_by(UserReport.timestamp.desc())
            .limit(limit)
        )
        return list((await self._session.scalars(statement)).all())


def _chronological[*T](
    statement: Select[*T],
    timestamp: SQLColumnExpression[datetime],
    identifier: SQLColumnExpression[UUID],
    cursor: Cursor[datetime] | None,
    limit: int,
    *,
    grouped: bool = False,
) -> Select[*T]:
    previous = cursor is not None and cursor.previous
    if cursor is not None:
        row = tuple_(timestamp, identifier)
        boundary = tuple_(cursor.value, UUID(int=cursor.identifier))
        comparison = row > boundary if previous else row < boundary
        statement = statement.having(comparison) if grouped else statement.where(comparison)
    ordering = (
        (timestamp.asc(), identifier.asc()) if previous else (timestamp.desc(), identifier.desc())
    )
    return statement.order_by(*ordering).limit(limit)


def _values(record: TelemetryRecord) -> dict[str, Any]:
    mapper = inspect(record).mapper
    return {attribute.key: getattr(record, attribute.key) for attribute in mapper.column_attrs}
