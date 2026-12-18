from datetime import UTC, datetime, timedelta
from uuid import UUID

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.discover.datasets import DatasetName
from erivo.domains.discover.models import SavedDiscoverQuery
from erivo.domains.discover.repository import DiscoverRepository
from erivo.domains.discover.schemas import (
    INT_MAX,
    PERIODS,
    AbsoluteTime,
    DiscoverDetail,
    DiscoverQuery,
    DiscoverResult,
    RelativeTime,
    SavedQueryIn,
    SavedQueryOut,
)
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.access import ProjectAccess


def _saved(row: SavedDiscoverQuery) -> SavedQueryOut:
    return SavedQueryOut(
        id=row.id,
        name=row.name,
        query=DiscoverQuery.model_validate(row.query),
        created_at=row.created_at.replace(tzinfo=UTC)
        if row.created_at.tzinfo is None
        else row.created_at,
    )


class DiscoverService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def query(
        self, user: AuthenticatedUser, org: str, project: str, query: DiscoverQuery
    ) -> DiscoverResult:
        window = query.time
        if isinstance(window, RelativeTime):
            now = datetime.now(UTC)
            window = AbsoluteTime(start=now - timedelta(hours=PERIODS[window.period]), end=now)
        comparison = (
            DiscoverQuery.previous(window) if query.compare == "previous" else query.compare
        )
        async with self._database.session() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            repository = DiscoverRepository(session)
            async with repository.budget():
                current = await repository.page(authorized.id, query, window)
                other = (
                    await repository.page(authorized.id, query, comparison) if comparison else None
                )
        return DiscoverResult(columns=query.columns, current=current, comparison=other)

    async def detail(
        self, user: AuthenticatedUser, org: str, project: str, dataset: DatasetName, item_id: str
    ) -> DiscoverDetail:
        row_id: int | UUID
        try:
            if dataset == "metrics":
                if not (item_id.isascii() and item_id.isdecimal() and len(item_id) <= 19):
                    raise ValueError
                row_id = int(item_id)
                if not 1 <= row_id <= INT_MAX:
                    raise ValueError
            else:
                row_id = UUID(item_id)
        except ValueError:
            raise not_found() from None
        async with self._database.session() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            detail = await DiscoverRepository(session).detail(authorized.id, dataset, row_id)
        if detail is None:
            raise not_found()
        return detail

    async def list_saved(
        self, user: AuthenticatedUser, org: str, project: str
    ) -> list[SavedQueryOut]:
        async with self._database.session() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            rows = await DiscoverRepository(session).list_saved(user.id, authorized.id)
        return [_saved(row) for row in rows]

    async def read_saved(
        self, user: AuthenticatedUser, org: str, project: str, query_id: int
    ) -> SavedQueryOut:
        async with self._database.session() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            row = await DiscoverRepository(session).find_saved(user.id, authorized.id, query_id)
        if row is None:
            raise not_found()
        return _saved(row)

    async def create_saved(
        self, user: AuthenticatedUser, org: str, project: str, body: SavedQueryIn
    ) -> SavedQueryOut:
        async with self._database.transaction() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            row = await DiscoverRepository(session).create_saved(user.id, authorized.id, body)
            if row is None:
                raise DomainError(
                    409, "discover_saved_limit", "Delete a saved Discover query first"
                )
            return _saved(row)

    async def update_saved(
        self, user: AuthenticatedUser, org: str, project: str, query_id: int, body: SavedQueryIn
    ) -> SavedQueryOut:
        async with self._database.transaction() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            row = await DiscoverRepository(session).update_saved(
                user.id, authorized.id, query_id, body
            )
            if row is None:
                raise not_found()
            return _saved(row)

    async def delete_saved(
        self, user: AuthenticatedUser, org: str, project: str, query_id: int
    ) -> None:
        async with self._database.transaction() as session:
            authorized = await ProjectAccess(session).require(user, org, project)
            if not await DiscoverRepository(session).delete_saved(user.id, authorized.id, query_id):
                raise not_found()
