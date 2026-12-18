from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import DBAPIError

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.fingerprints.repository import Fact, FingerprintsRepository, TagStats
from erivo.domains.fingerprints.schemas import (
    BlockReason,
    FingerprintOut,
    FingerprintsOut,
    UnmergeIn,
    UnmergeOut,
)
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.issues.models import Issue
from erivo.domains.issues.repository import IssueRepository
from erivo.domains.projects.repository import ProjectRepository


@dataclass(slots=True)
class History:
    first: Fact | None = None
    last: Fact | None = None
    first_release: str | None = None
    last_release: str | None = None
    count: int = 0
    buckets: Counter[datetime] = field(default_factory=Counter[datetime])
    tags: dict[tuple[str, str], TagStats] = field(default_factory=dict[tuple[str, str], TagStats])

    def add(self, fact: Fact, indexed_tags: set[tuple[str, str]]) -> None:
        self.first = self.first or fact
        self.last = fact
        if fact.release is not None:
            if self.first_release is None:
                self.first_release = fact.release
            self.last_release = fact.release
        self.count += 1
        self.buckets[fact.timestamp.replace(minute=0, second=0, microsecond=0)] += 1
        for pair in fact.tags.items():
            if pair not in indexed_tags:
                continue
            if stats := self.tags.get(pair):
                stats.count += 1
                stats.last_seen = fact.timestamp
            else:
                self.tags[pair] = TagStats(1, fact.timestamp, fact.timestamp)

    def apply(self, issue: Issue) -> None:
        if self.first is None or self.last is None:
            raise incomplete()
        issue.first_seen = self.first.timestamp
        issue.last_seen = self.last.timestamp
        issue.first_release = self.first_release
        issue.last_release = self.last_release
        issue.times_seen = self.count
        issue.level = self.last.level
        issue.platform = self.last.platform


def incomplete() -> DomainError:
    return DomainError(409, "incomplete_history", "The issue history cannot be split exactly")


class FingerprintsService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_fingerprints(
        self, user: AuthenticatedUser, org: str, issue_id: int
    ) -> FingerprintsOut:
        async with self._database.session() as session:
            issue = (await IssueAccess(session).require(user, issue_id, org)).issue
            repository = FingerprintsRepository(session)
            mappings = await repository.mappings(issue)
            examples = await repository.examples(issue)
            counts: Counter[bytes] = Counter()
            strategies: defaultdict[bytes, list[str]] = defaultdict(list)
            for digest, strategy, count in await repository.counts(issue):
                counts[digest] += count
                strategies[digest].append(strategy)
            reason: BlockReason | None = None
            if len(mappings) < 2:
                reason = "single_fingerprint"
            elif (
                not all(revision is not None and counts[digest] for digest, revision in mappings)
                or set(counts) != {digest for digest, _ in mappings}
                or counts.total() != issue.times_seen
                or await repository.has_unattributed_payload(issue)
            ):
                reason = "incomplete_history"
            return FingerprintsOut(
                fingerprints=[
                    FingerprintOut(
                        fingerprint=digest.hex(),
                        revision=revision,
                        times_seen=counts[digest],
                        latest_event_id=examples[digest][0].hex if digest in examples else None,
                        strategies=strategies[digest],
                    )
                    for digest, revision in mappings
                ],
                unavailable_reason=reason,
            )

    async def unmerge(
        self, user: AuthenticatedUser, org: str, issue_id: int, body: UnmergeIn
    ) -> UnmergeOut:
        # Preflight before taking an SQLite writer lock or locking another tenant's project.
        async with self._database.session() as session:
            source = (await IssueAccess(session).require(user, issue_id, org, write=True)).issue
            project_id, short_id = source.project_id, source.short_id

        try:
            return await self._split_locked(user, org, issue_id, body, project_id, short_id)
        except DBAPIError as exc:
            # Retention doesn't use project locks. PostgreSQL may abort one of two
            # overlapping writers; neither partial movement nor a receipt can survive.
            if getattr(exc.orig, "sqlstate", None) not in {"40P01", "40001"}:
                raise
            raise DomainError(409, "unmerge_busy", "The history changed; retry the split") from exc

    async def _split_locked(
        self,
        user: AuthenticatedUser,
        org: str,
        issue_id: int,
        body: UnmergeIn,
        project_id: int,
        short_id: int,
    ) -> UnmergeOut:
        digest = bytes.fromhex(body.fingerprint)
        async with self._database.transaction() as session:
            projects = ProjectRepository(session)
            project = (await projects.lock_many([project_id])).get(project_id)
            if project is None:
                raise not_found()
            locked = await IssueRepository(session).lock_many([issue_id], project.organization_id)
            if not locked or (locked[0].project_id, locked[0].short_id) != (project_id, short_id):
                raise not_found()
            source = (await IssueAccess(session).require(user, issue_id, org, write=True)).issue
            repository = FingerprintsRepository(session)
            found = await repository.route(project_id, digest)
            if found is None:
                raise DomainError(409, "stale_fingerprint", "Refresh fingerprints before splitting")
            route, owner = found
            if route.split_source_short_id == short_id and route.split_revision == body.revision:
                await IssueAccess(session).require(user, owner, org, write=True)
                return UnmergeOut(issue_id=str(owner))
            if owner != issue_id or route.revision != body.revision:
                raise DomainError(409, "stale_fingerprint", "Refresh fingerprints before splitting")

            mappings = await repository.mappings(source)
            if len(mappings) < 2:
                raise DomainError(409, "single_fingerprint", "An issue must keep a fingerprint")
            indexed_tags = await repository.indexed_tags(issue_id)
            remaining, moved = await self._partition(
                repository, source, digest, indexed_tags, mappings
            )
            examples = await repository.examples(source)
            destination = Issue(
                project_id=project_id,
                short_id=await projects.next_issue_counter(project_id),
                title=examples[digest][1]
                if digest in examples
                else f"Fingerprint {body.fingerprint}",
                culprit="",
                type="default",
                meta={},
            )
            lite_id = await repository.lite_issue_id()
            if lite_id is not None:
                destination.id = lite_id
            remaining.apply(source)
            moved.apply(destination)
            session.add(destination)
            await session.flush()
            await repository.move(source, destination, route)
            await self._rebucket(repository, source, destination, remaining, moved)
            await repository.rebuild_tags(source.id, destination.id, remaining.tags, moved.tags)
            return UnmergeOut(issue_id=str(destination.id))

    @staticmethod
    async def _partition(
        repository: FingerprintsRepository,
        issue: Issue,
        digest: bytes,
        indexed_tags: set[tuple[str, str]],
        mappings: list[tuple[bytes, UUID | None]],
    ) -> tuple[History, History]:
        remaining, moved = History(), History()
        encountered: set[bytes] = set()
        async for fact in repository.facts(issue):
            encountered.add(fact.hash)
            (moved if fact.hash == digest else remaining).add(fact, indexed_tags)
        if (
            encountered != {key for key, revision in mappings if revision is not None}
            or len(encountered) != len(mappings)
            or moved.count + remaining.count != issue.times_seen
            or await repository.has_unattributed_payload(issue)
        ):
            raise incomplete()
        return remaining, moved

    @staticmethod
    async def _rebucket(
        repository: FingerprintsRepository,
        source: Issue,
        destination: Issue,
        remaining: History,
        moved: History,
    ) -> None:
        rows: list[dict[str, int | datetime]] = []
        for bucket, total in await repository.take_buckets(source.id):
            if total != remaining.buckets[bucket] + moved.buckets[bucket]:
                raise incomplete()
            # Do not recreate buckets that retention has already removed.
            for issue, history in ((source, remaining), (destination, moved)):
                if count := history.buckets[bucket]:
                    rows.append({"issue_id": issue.id, "bucket": bucket, "count": count})
        await repository.store_buckets(rows)
