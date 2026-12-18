from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, and_, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from erivo.core.sql import is_sqlite
from erivo.domains.events.models import Event
from erivo.domains.fingerprints.models import FingerprintOccurrence, FingerprintRoute
from erivo.domains.issues.models import (
    Issue,
    IssueFingerprint,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
)


class Fact(NamedTuple):
    hash: bytes
    timestamp: datetime
    level: str
    platform: str
    release: str | None
    tags: dict[str, str]


@dataclass(slots=True)
class TagStats:
    count: int
    first_seen: datetime
    last_seen: datetime


class FingerprintsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _occurrence_match(
        project_id: InstrumentedAttribute[int], event_id: InstrumentedAttribute[UUID]
    ) -> ColumnElement[bool]:
        return and_(
            FingerprintOccurrence.project_id == project_id,
            FingerprintOccurrence.event_id == event_id,
        )

    async def mappings(self, issue: Issue) -> list[tuple[bytes, UUID | None]]:
        rows = await self._session.execute(
            select(IssueFingerprint.hash, FingerprintRoute.revision)
            .outerjoin(FingerprintRoute)
            .where(
                IssueFingerprint.project_id == issue.project_id,
                IssueFingerprint.issue_id == issue.id,
            )
            .order_by(IssueFingerprint.hash)
        )
        return [(digest, revision) for digest, revision in rows]

    async def counts(self, issue: Issue) -> list[tuple[bytes, str, int]]:
        rows = await self._session.execute(
            select(FingerprintOccurrence.hash, FingerprintOccurrence.strategy, func.count())
            .join_from(IssueOccurrence, FingerprintOccurrence)
            .where(
                IssueOccurrence.project_id == issue.project_id, IssueOccurrence.issue_id == issue.id
            )
            .group_by(FingerprintOccurrence.hash, FingerprintOccurrence.strategy)
            .order_by(FingerprintOccurrence.strategy)
        )
        return [(digest, strategy, count) for digest, strategy, count in rows]

    async def examples(self, issue: Issue) -> dict[bytes, tuple[UUID, str]]:
        ranked = (
            select(
                FingerprintOccurrence.hash,
                Event.event_id,
                Event.title,
                func.row_number()
                .over(
                    partition_by=FingerprintOccurrence.hash,
                    order_by=(Event.timestamp.desc(), Event.received_at.desc(), Event.event_id),
                )
                .label("position"),
            )
            .join_from(
                Event,
                FingerprintOccurrence,
                self._occurrence_match(Event.project_id, Event.event_id),
            )
            .join(
                IssueOccurrence,
                and_(
                    IssueOccurrence.project_id == Event.project_id,
                    IssueOccurrence.event_id == Event.event_id,
                    IssueOccurrence.received_at == Event.received_at,
                    IssueOccurrence.issue_id == Event.issue_id,
                ),
            )
            .where(Event.project_id == issue.project_id, Event.issue_id == issue.id)
            .subquery()
        )
        rows = await self._session.execute(
            select(ranked.c.hash, ranked.c.event_id, ranked.c.title).where(ranked.c.position == 1)
        )
        return {digest: (event_id, title) for digest, event_id, title in rows}

    async def route(self, project_id: int, digest: bytes) -> tuple[FingerprintRoute, int] | None:
        row = (
            await self._session.execute(
                select(FingerprintRoute, IssueFingerprint.issue_id)
                .join_from(IssueFingerprint, FingerprintRoute)
                .where(IssueFingerprint.project_id == project_id, IssueFingerprint.hash == digest)
            )
        ).one_or_none()
        return (row[0], row[1]) if row is not None else None

    async def facts(self, issue: Issue) -> AsyncIterator[Fact]:
        rows = await self._session.stream(
            select(
                FingerprintOccurrence.hash,
                IssueOccurrence.timestamp,
                IssueOccurrence.level,
                IssueOccurrence.platform,
                IssueOccurrence.release,
                IssueOccurrence.tags,
            )
            .join_from(IssueOccurrence, FingerprintOccurrence)
            .where(
                IssueOccurrence.project_id == issue.project_id, IssueOccurrence.issue_id == issue.id
            )
            .order_by(IssueOccurrence.timestamp, IssueOccurrence.event_id)
            .execution_options(yield_per=1000)
        )
        try:
            async for row in rows:
                yield Fact(*row)
        finally:
            await rows.close()

    async def has_unattributed_payload(self, issue: Issue) -> bool:
        attributed = (
            select(IssueOccurrence.event_id)
            .join_from(IssueOccurrence, FingerprintOccurrence)
            .join_from(FingerprintOccurrence, IssueFingerprint)
            .where(
                IssueOccurrence.project_id == Event.project_id,
                IssueOccurrence.event_id == Event.event_id,
                IssueOccurrence.received_at == Event.received_at,
                IssueOccurrence.issue_id == Event.issue_id,
                IssueFingerprint.issue_id == Event.issue_id,
            )
            .exists()
        )
        return bool(
            await self._session.scalar(
                select(
                    select(Event.event_id)
                    .where(
                        Event.project_id == issue.project_id,
                        Event.issue_id == issue.id,
                        ~attributed,
                    )
                    .exists()
                )
            )
        )

    async def move(self, source: Issue, dest: Issue, route: FingerprintRoute) -> None:
        attrs = (
            FingerprintOccurrence.project_id == source.project_id,
            FingerprintOccurrence.hash == route.hash,
        )
        from_hash = select(FingerprintOccurrence.event_id).where(*attrs)
        await self._session.execute(
            update(IssueOccurrence)
            .where(
                IssueOccurrence.project_id == source.project_id,
                IssueOccurrence.issue_id == source.id,
                IssueOccurrence.event_id.in_(from_hash),
            )
            .values(issue_id=dest.id)
        )
        # Match the saved instance, not only its SDK ID (receipts can eventually expire).
        received_match = (
            select(IssueOccurrence.event_id)
            .where(
                IssueOccurrence.project_id == Event.project_id,
                IssueOccurrence.issue_id == dest.id,
                IssueOccurrence.event_id == Event.event_id,
                IssueOccurrence.received_at == Event.received_at,
            )
            .exists()
        )
        await self._session.execute(
            update(Event)
            .where(
                Event.project_id == source.project_id, Event.issue_id == source.id, received_match
            )
            .values(issue_id=dest.id)
        )
        await self._session.execute(
            update(IssueFingerprint)
            .where(
                IssueFingerprint.project_id == source.project_id,
                IssueFingerprint.hash == route.hash,
            )
            .values(issue_id=dest.id)
        )
        route.split_revision = route.revision
        route.split_source_short_id = source.short_id
        route.revision = uuid4()

    async def lite_issue_id(self) -> int | None:
        if not is_sqlite(self._session):
            return None
        live = await self._session.scalar(select(func.max(Issue.id)))
        retired = await self._session.scalar(select(func.max(FingerprintRoute.retired_issue_id)))
        return max(live or 0, retired or 0) + 1

    async def take_buckets(self, issue_id: int) -> list[tuple[datetime, int]]:
        rows = await self._session.execute(
            delete(IssueStatBucket)
            .where(IssueStatBucket.issue_id == issue_id)
            .returning(IssueStatBucket.bucket, IssueStatBucket.count)
        )
        return [(bucket, count) for bucket, count in rows]

    async def store_buckets(self, rows: list[dict[str, int | datetime]]) -> None:
        if rows:
            await self._session.execute(insert(IssueStatBucket), rows)

    async def indexed_tags(self, issue_id: int) -> set[tuple[str, str]]:
        rows = await self._session.execute(
            select(IssueTagValue.key, IssueTagValue.value).where(IssueTagValue.issue_id == issue_id)
        )
        return {(key, value) for key, value in rows}

    async def rebuild_tags(
        self,
        source_id: int,
        destination_id: int,
        remaining: dict[tuple[str, str], TagStats],
        moved: dict[tuple[str, str], TagStats],
    ) -> None:
        await self._session.execute(
            delete(IssueTagValue).where(IssueTagValue.issue_id == source_id)
        )
        rows = [
            {
                "issue_id": issue_id,
                "key": key,
                "value": value,
                "count": stats.count,
                "first_seen": stats.first_seen,
                "last_seen": stats.last_seen,
            }
            for issue_id, tags in ((source_id, remaining), (destination_id, moved))
            for (key, value), stats in tags.items()
        ]
        if rows:
            await self._session.execute(insert(IssueTagValue), rows)
