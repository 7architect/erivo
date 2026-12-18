from collections.abc import AsyncGenerator, Sequence
from datetime import datetime
from typing import cast as type_cast
from uuid import UUID

from sqlalchemy import Row, Select, String, and_, case, cast, func, or_, select, tuple_, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from erivo.domains.events.models import Event
from erivo.domains.projects.models import Project
from erivo.domains.teams.repository import visible_projects
from erivo.domains.telemetry.models import LogRecord, ProfileRecord, ReplaySegment, Transaction

# These are response/work limits, not retention or sampling rules.
ITEM_LIMIT = 500
ERROR_SCAN_LIMIT = 2_000


type ErrorRow = Row[UUID, int, str, int, datetime, str, str, bytes]
type TransactionRow = Row[
    int,
    str,
    UUID,
    datetime,
    str,
    str | None,
    str | None,
    int | None,
    object,
    str | None,
    str | None,
]
type LogRow = Row[int, str, UUID, datetime, str, str, str | None]
type ReplayRow = Row[int, str, UUID, datetime]
type ProfileRow = Row[int, str, UUID, datetime, UUID | None, str | None]


type ProjectIds = Select[int] | Select[tuple[int]]


def project_ids(organization_id: int, user_id: int, *, superuser: bool) -> ProjectIds:
    statement = select(Project.id) if superuser else visible_projects(user_id)
    return statement.where(Project.organization_id == organization_id).correlate(None)


def _hex(expression: ColumnElement[str]) -> ColumnElement[str]:
    return func.lower(func.replace(expression, "-", ""))


class TimelineRepository:
    def __init__(self, session: AsyncSession, projects: ProjectIds) -> None:
        self._session = session
        self._projects = projects

    async def errors(self) -> AsyncGenerator[Sequence[ErrorRow]]:
        # Error trace context is only in the compressed payload. Scan newest received
        # records in bounded batches and never fetch payloads from other projects.
        statement = (
            select(
                Event.event_id,
                Event.project_id,
                Project.slug,
                Event.issue_id,
                Event.timestamp,
                Event.title,
                Event.level,
                Event.payload,
            )
            .join(Project, Project.id == Event.project_id)
            .where(Event.project_id.in_(self._projects))
            .order_by(Event.received_at.desc(), Event.event_id.desc())
            .limit(ERROR_SCAN_LIMIT + 1)
        )
        result = await self._session.stream(statement)
        try:
            while batch := await result.fetchmany(32):
                yield batch
        finally:
            await result.close()

    async def transactions(self, trace_id: UUID) -> AsyncGenerator[TransactionRow]:
        statement = (
            select(
                Transaction.project_id,
                Project.slug,
                Transaction.id,
                Transaction.started_at,
                Transaction.name,
                Transaction.span_id,
                Transaction.parent_span_id,
                Transaction.duration_ms,
                Transaction.spans,
                Transaction.payload["type"].as_string(),
                Transaction.payload["root"]["span_id"].as_string(),
            )
            .join(Project, Project.id == Transaction.project_id)
            .where(Transaction.project_id.in_(self._projects), Transaction.trace_id == trace_id)
            .order_by(Transaction.started_at, Transaction.project_id, Transaction.id)
            .limit(ITEM_LIMIT + 1)
        )
        result = await self._session.stream(statement)
        try:
            async for row in result.yield_per(16):
                yield type_cast(TransactionRow, row)
        finally:
            await result.close()

    async def logs(self, trace_id: UUID) -> Sequence[LogRow]:
        statement = (
            select(
                LogRecord.project_id,
                Project.slug,
                LogRecord.id,
                LogRecord.timestamp,
                func.substr(LogRecord.body, 1, 500, type_=String),
                LogRecord.level,
                LogRecord.span_id,
            )
            .join(Project, Project.id == LogRecord.project_id)
            .where(LogRecord.project_id.in_(self._projects), LogRecord.trace_id == trace_id)
            .order_by(LogRecord.timestamp, LogRecord.project_id, LogRecord.id)
            .limit(ITEM_LIMIT + 1)
        )
        return (await self._session.execute(statement)).all()

    async def replays(
        self,
        trace_id: UUID,
        replay_refs: set[tuple[int, UUID]],
    ) -> Sequence[ReplayRow]:
        payload = ReplaySegment.payload
        postgres = self._session.get_bind().dialect.name == "postgresql"
        if postgres:
            # jsonb_array_elements_text raises for a scalar (including JSON null).
            array = type_coerce(payload["trace_ids"], JSONB)
            values = func.jsonb_array_elements_text(
                case((func.jsonb_typeof(array) == "array", array))
            ).table_valued("value")
        else:
            values = func.json_each(payload, "$.trace_ids").table_valued("value")
        array_match = (
            select(1)
            .select_from(values)
            .where(_hex(values.c.value) == trace_id.hex)
            .correlate(ReplaySegment)
            .exists()
        )
        if not postgres:
            array_match = and_(func.json_type(payload, "$.trace_ids") == "array", array_match)
        related = and_(
            ReplaySegment.kind == "event",
            or_(
                array_match,
                _hex(payload["trace_id"].as_string()) == trace_id.hex,
                _hex(payload["contexts"]["trace"]["trace_id"].as_string()) == trace_id.hex,
            ),
        )
        if replay_refs:
            related = or_(
                related, tuple_(ReplaySegment.project_id, ReplaySegment.replay_id).in_(replay_refs)
            )
        timestamp = func.min(ReplaySegment.timestamp)
        statement = (
            select(ReplaySegment.project_id, Project.slug, ReplaySegment.replay_id, timestamp)
            .join(Project, Project.id == ReplaySegment.project_id)
            .where(ReplaySegment.project_id.in_(self._projects), related)
            .group_by(ReplaySegment.project_id, Project.slug, ReplaySegment.replay_id)
            .order_by(timestamp, ReplaySegment.project_id, ReplaySegment.replay_id)
            .limit(ITEM_LIMIT + 1)
        )
        return (await self._session.execute(statement)).all()

    async def profiles(self, trace_id: UUID) -> Sequence[ProfileRow]:
        payload = ProfileRecord.payload
        nested_id = payload["transaction"]["id"].as_string()
        linked_transaction = (
            select(1)
            .where(
                Transaction.project_id == ProfileRecord.project_id,
                Transaction.trace_id == trace_id,
                or_(
                    Transaction.id == ProfileRecord.transaction_id,
                    and_(
                        ProfileRecord.transaction_id.is_(None),
                        _hex(cast(Transaction.id, String)) == _hex(nested_id),
                    ),
                ),
            )
            .correlate(ProfileRecord)
            .exists()
        )
        statement = (
            select(
                ProfileRecord.project_id,
                Project.slug,
                ProfileRecord.id,
                ProfileRecord.timestamp,
                ProfileRecord.transaction_id,
                nested_id,
            )
            .join(Project, Project.id == ProfileRecord.project_id)
            .where(
                ProfileRecord.project_id.in_(self._projects),
                or_(
                    linked_transaction,
                    _hex(payload["trace_id"].as_string()) == trace_id.hex,
                    _hex(payload["transaction"]["trace_id"].as_string()) == trace_id.hex,
                    _hex(payload["contexts"]["trace"]["trace_id"].as_string()) == trace_id.hex,
                ),
            )
            .order_by(ProfileRecord.timestamp, ProfileRecord.project_id, ProfileRecord.id)
            .limit(ITEM_LIMIT + 1)
        )
        return (await self._session.execute(statement)).all()
