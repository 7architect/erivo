from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from math import isfinite
from operator import eq, ge, gt, le, lt, ne
from time import monotonic
from typing import Any, cast
from uuid import UUID

from aiosqlite import Connection
from sqlalchemy import (
    Double,
    Text,
    and_,
    case,
    delete,
    distinct,
    func,
    insert,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement, Select

from erivo.api.errors import DomainError
from erivo.core.types import json_type
from erivo.domains.discover.datasets import BUCKETS, DATASETS, Dataset, DatasetName
from erivo.domains.discover.models import SavedDiscoverQuery
from erivo.domains.discover.schemas import (
    MAX_DIMENSIONS,
    MAX_TEXT,
    AbsoluteTime,
    Aggregate,
    DiscoverDetail,
    DiscoverPage,
    DiscoverQuery,
    DiscoverRow,
    FilterGroup,
    FilterNode,
    SavedQueryIn,
    Scalar,
)
from erivo.domains.events.models import Event
from erivo.domains.identity.models import User

SAVED_LIMIT = 50
SQL_TIMEOUT_SECONDS = 3
COMPARISONS: dict[str, Callable[[Any, Any], ColumnElement[bool]]] = {
    "eq": eq,
    "ne": ne,
    "gt": gt,
    "gte": ge,
    "lt": lt,
    "lte": le,
}


def _scalar(value: object) -> Scalar:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, float) and not isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Unexpected Discover scalar: {type(value)}")


class DiscoverRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._sqlite = session.get_bind().dialect.name == "sqlite"

    @asynccontextmanager
    async def budget(self) -> AsyncGenerator[None]:
        driver: Connection | None = None
        try:
            if self._sqlite:
                connection = await self._session.connection()
                raw = await connection.get_raw_connection()
                driver = cast("Connection", raw.driver_connection)
                deadline = monotonic() + SQL_TIMEOUT_SECONDS
                await driver.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
            else:
                await self._session.execute(
                    select(
                        func.set_config("statement_timeout", str(SQL_TIMEOUT_SECONDS * 1000), True)
                    )
                )
            yield
        except DBAPIError as exc:
            if (
                getattr(exc.orig, "sqlite_errorname", None) == "SQLITE_INTERRUPT"
                or getattr(exc.orig, "sqlstate", None) == "57014"
            ):
                raise DomainError(422, "discover_timeout", "Narrow the Discover query") from exc
            raise
        finally:
            if driver is not None:
                await driver.set_progress_handler(None, 0)  # pyright: ignore[reportArgumentType]

    def _field(self, dataset: Dataset, name: str) -> ColumnElement[Any]:
        if name in BUCKETS:
            stamp = dataset.column("timestamp")
            if self._sqlite:
                # SQLite DateTime is stored as UTC text. Avoid strftime rounding the last
                # sub-millisecond of a bucket into the next one.
                day = func.substr(stamp, 1, 10)
                hour = func.substr(stamp, 12, 2) if name == "time.hour" else literal("00")
                return day.op("||")("T").op("||")(hour).op("||")(":00:00Z")
            pg_pattern = (
                'YYYY-MM-DD"T"HH24":00:00Z"' if name == "time.hour" else 'YYYY-MM-DD"T00:00:00Z"'
            )
            return func.to_char(func.timezone("UTC", stamp), pg_pattern)
        if name in dataset.fields:
            return dataset.column(name)

        _, _, key = name.partition(".")
        column = dataset.table.c[dataset.dimensions_column]
        if self._sqlite:
            path = f'$."{key}"'
            kind = func.json_type(column, path)
            return case(
                (kind == "true", "true"),
                (kind == "false", "false"),
                (
                    kind.in_(("text", "integer", "real")),
                    sql_cast(func.json_extract(column, path), Text),
                ),
            )
        kind = func.jsonb_typeof(column[key])
        return case((kind.in_(("string", "number", "boolean")), column[key].as_string()))

    def _projection(self, dataset: Dataset, name: str) -> ColumnElement[Any]:
        column = self._field(dataset, name)
        # Clip before data leaves the DB and before grouping, so visible group keys stay unique.
        return func.substr(column, 1, MAX_TEXT) if dataset.field_kind(name) == "text" else column

    def _filter(self, dataset: Dataset, node: FilterNode) -> ColumnElement[bool]:
        if isinstance(node, FilterGroup):
            children = (self._filter(dataset, child) for child in node.children)
            return and_(*children) if node.op == "and" else or_(*children)
        field = self._field(dataset, node.field)
        value = node.operand(dataset.field_kind(node.field))
        if node.op == "exists":
            return field.is_not(None)
        if node.op == "not_exists":
            return field.is_(None)
        if node.op == "contains":
            position = func.instr(field, value) if self._sqlite else func.strpos(field, value)
            return position > 0
        return COMPARISONS[node.op](field, value)

    def _aggregate(self, dataset: Dataset, aggregate: Aggregate) -> ColumnElement[Any]:
        if aggregate.field is None:
            return func.count()
        field = self._field(dataset, aggregate.field)
        match aggregate.function:
            case "count":
                return func.count(field)
            case "count_unique":
                return func.count(distinct(field))
            case "sum":
                return func.sum(sql_cast(field, Double))
            case "avg":
                return func.avg(sql_cast(field, Double))
            case "min":
                return func.min(field)
            case "max":
                return func.max(field)

    def statement(self, project_id: int, query: DiscoverQuery, window: AbsoluteTime) -> Select[Any]:
        dataset = DATASETS[query.dataset]
        timestamp, row_id = dataset.column("timestamp"), dataset.column("id")
        predicates = [
            dataset.table.c.project_id == project_id,
            timestamp >= window.start,
            timestamp < window.end,
        ]
        if query.filter is not None:
            predicates.append(self._filter(dataset, query.filter))
        if query.aggregates:
            groups = [
                self._projection(dataset, name).label(f"d{i}")
                for i, name in enumerate(query.group_by)
            ]
            aggregates = [
                self._aggregate(dataset, agg).label(f"a{i}")
                for i, agg in enumerate(query.aggregates)
            ]
            statement = (
                select(*groups, *aggregates)
                .group_by(*groups)
                .order_by(
                    aggregates[0].desc().nulls_last(),
                    *(group.asc().nulls_last() for group in groups),
                )
            )
        else:
            statement = select(
                row_id, *(self._projection(dataset, name) for name in query.columns)
            ).order_by(timestamp.desc(), row_id.desc())
        return (
            statement.select_from(dataset.table)
            .where(*predicates)
            .limit(query.limit + 1)
            .offset(query.offset)
        )

    async def page(
        self, project_id: int, query: DiscoverQuery, window: AbsoluteTime
    ) -> DiscoverPage:
        result = await self._session.execute(self.statement(project_id, query, window))
        rows = result.all()
        result_rows: list[DiscoverRow] = []
        for row in rows[: query.limit]:
            values = tuple(row)
            row_id = None if query.aggregates else str(values[0])
            columns = values if query.aggregates else values[1:]
            result_rows.append(
                DiscoverRow(
                    id=row_id,
                    values={
                        name: _scalar(value)
                        for name, value in zip(query.columns, columns, strict=True)
                    },
                )
            )
        return DiscoverPage(
            start=window.start, end=window.end, rows=result_rows, has_more=len(rows) > query.limit
        )

    async def detail(
        self, project_id: int, name: DatasetName, row_id: UUID | int
    ) -> DiscoverDetail | None:
        dataset = DATASETS[name]
        columns = [self._projection(dataset, field).label(field) for field in dataset.fields]
        statement = select(*columns, dataset.table.c[dataset.dimensions_column].label("dimensions"))
        if name == "events":
            # Include received_at so PostgreSQL can prune partitions and check the matching copy.
            payload = (
                select(Event.event_id)
                .where(
                    Event.project_id == dataset.table.c.project_id,
                    Event.event_id == dataset.column("id"),
                    Event.received_at == dataset.column("received_at"),
                )
                .exists()
            )
            statement = statement.add_columns(payload.label("payload_available"))
        statement = statement.where(
            dataset.table.c.project_id == project_id, dataset.column("id") == row_id
        )
        row = (await self._session.execute(statement)).mappings().one_or_none()
        if row is None:
            return None
        dimensions = cast("Mapping[str, object]", row["dimensions"])
        shown: dict[str, Scalar] = {}
        for key, value in dimensions.items():
            if len(key) <= 128 and isinstance(value, (str, int, float, bool)):
                shown[key] = value[:MAX_TEXT] if isinstance(value, str) else _scalar(value)
                if len(shown) == MAX_DIMENSIONS:
                    break
        return DiscoverDetail(
            dataset=name,
            id=str(row_id),
            values={field: _scalar(row[field]) for field in dataset.fields},
            dimensions=shown,
            payload_available=row.get("payload_available"),
        )

    @staticmethod
    def _owned(user_id: int, project_id: int) -> ColumnElement[bool]:
        return and_(
            SavedDiscoverQuery.user_id == user_id, SavedDiscoverQuery.project_id == project_id
        )

    async def list_saved(self, user_id: int, project_id: int) -> list[SavedDiscoverQuery]:
        statement = (
            select(SavedDiscoverQuery)
            .where(self._owned(user_id, project_id))
            .order_by(SavedDiscoverQuery.id.desc())
            .limit(SAVED_LIMIT)
        )
        return list((await self._session.scalars(statement)).all())

    async def find_saved(
        self, user_id: int, project_id: int, query_id: int
    ) -> SavedDiscoverQuery | None:
        return await self._session.scalar(
            select(SavedDiscoverQuery).where(
                self._owned(user_id, project_id), SavedDiscoverQuery.id == query_id
            )
        )

    async def create_saved(
        self, user_id: int, project_id: int, body: SavedQueryIn
    ) -> SavedDiscoverQuery | None:
        if not self._sqlite:
            # Serialize quota checks for the same owner without locking telemetry's project row.
            await self._session.scalar(
                select(User.id).where(User.id == user_id).with_for_update(key_share=True)
            )
        count = select(func.count()).where(self._owned(user_id, project_id)).scalar_subquery()
        # In SQLite the quota check is part of the write statement, not an earlier read.
        candidate = select(
            literal(user_id),
            literal(project_id),
            literal(body.name),
            literal(body.query.model_dump(mode="json"), type_=json_type()),
        ).where(count < SAVED_LIMIT)
        statement = (
            insert(SavedDiscoverQuery)
            .from_select(["user_id", "project_id", "name", "query"], candidate)
            .returning(SavedDiscoverQuery)
        )
        return await self._session.scalar(statement)

    async def update_saved(
        self, user_id: int, project_id: int, query_id: int, body: SavedQueryIn
    ) -> SavedDiscoverQuery | None:
        statement = (
            update(SavedDiscoverQuery)
            .where(self._owned(user_id, project_id), SavedDiscoverQuery.id == query_id)
            .values(name=body.name, query=body.query.model_dump(mode="json"))
            .returning(SavedDiscoverQuery)
        )
        return await self._session.scalar(statement)

    async def delete_saved(self, user_id: int, project_id: int, query_id: int) -> bool:
        statement = (
            delete(SavedDiscoverQuery)
            .where(self._owned(user_id, project_id), SavedDiscoverQuery.id == query_id)
            .returning(SavedDiscoverQuery.id)
        )
        return await self._session.scalar(statement) is not None
