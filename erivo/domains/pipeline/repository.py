from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import Any, NamedTuple, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import Table, bindparam, case, func, insert, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import insert_for, is_sqlite
from erivo.domains.alerts.models import NotificationOutbox
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.fingerprints.models import FingerprintOccurrence, FingerprintRoute
from erivo.domains.ingest.buffer import Entry
from erivo.domains.issues.models import (
    Issue,
    IssueFingerprint,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
    IssueTeamAssignment,
)
from erivo.domains.outcomes.models import Outcome
from erivo.domains.pipeline.normalize import Normalized
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.projects.models import Project
from erivo.domains.projects.schemas import OwnershipOut
from erivo.domains.releases.models import Release, ReleaseProject


class EventRecord(NamedTuple):
    event_id: UUID
    received_at: datetime
    project_id: int
    issue_id: int
    timestamp: datetime
    level: str
    platform: str
    release: str | None
    environment: str | None
    transaction: str | None
    title: str
    user_key: str | None
    payload: bytes

    @classmethod
    def from_event(cls, event: Normalized, issue_id: int) -> "EventRecord":
        return cls(
            event_id=event.event_id,
            received_at=event.received,
            project_id=event.entry.project_id,
            issue_id=issue_id,
            timestamp=event.timestamp,
            level=event.level,
            platform=event.platform,
            release=event.release,
            environment=event.environment,
            transaction=event.transaction,
            title=event.group.title,
            user_key=event.user_key,
            payload=event.payload,
        )


class PipelineRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def reserve_telemetry(self, entries: list[Entry]) -> set[tuple[int, str]]:
        if not entries:
            return set()
        identities = {
            (
                entry.project_id,
                uuid5(NAMESPACE_URL, f"erivo/stream/{entry.delivery_id}/{entry.event_id}"),
            ): entry
            for entry in entries
        }
        rows = [
            {
                "project_id": project_id,
                "event_id": receipt_id,
                "received_at": datetime.fromtimestamp(entry.received_ms / 1000, UTC),
            }
            for (project_id, receipt_id), entry in identities.items()
        ]
        accepted = await self._reserve_receipts(rows)
        return {
            (project_id, identities[project_id, event_id].delivery_id)
            for project_id, event_id in accepted
        }

    async def reserve_events(self, events: list[Normalized]) -> set[tuple[int, UUID]]:
        return await self._reserve_receipts(
            [
                {
                    "project_id": event.entry.project_id,
                    "event_id": event.event_id,
                    "received_at": event.received,
                }
                for event in events
            ]
        )

    async def _reserve_receipts(self, rows: list[dict[str, Any]]) -> set[tuple[int, UUID]]:
        if not rows:
            return set()
        # SQLAlchemy batches RETURNING inserts within the active transaction.
        statement = (
            insert_for(self._session, EventReceipt.__table__)
            .on_conflict_do_nothing()
            .returning(EventReceipt.project_id, EventReceipt.event_id)
        )
        inserted = await self._session.execute(statement, rows)
        return {(row["project_id"], row["event_id"]) for row in inserted.mappings()}

    async def find_issues(self, keys: list[tuple[int, bytes]]) -> dict[tuple[int, bytes], int]:
        # Merge and split can change a route even while the old issue is still alive.
        by_project: dict[int, list[bytes]] = {}
        for project_id, digest in keys:
            by_project.setdefault(project_id, []).append(digest)

        mapping: dict[tuple[int, bytes], int] = {}
        for project_id, hashes in by_project.items():
            for chunk in batched(hashes, 500, strict=False):
                rows = await self._session.execute(
                    select(IssueFingerprint.hash, IssueFingerprint.issue_id).where(
                        IssueFingerprint.project_id == project_id, IssueFingerprint.hash.in_(chunk)
                    )
                )
                mapping.update({(project_id, digest): issue_id for digest, issue_id in rows})
        return mapping

    async def create_issues(
        self, project_id: int, candidates: list[tuple[Normalized, OwnershipOut | None]]
    ) -> dict[tuple[int, bytes], int]:
        # The project is already locked; reserve a contiguous range in this transaction.
        last_id = (
            await self._session.execute(
                update(Project)
                .where(Project.id == project_id)
                .values(issue_counter=Project.issue_counter + len(candidates))
                .returning(Project.issue_counter)
            )
        ).scalar_one()
        first_id = last_id - len(candidates) + 1
        rows = [
            {
                "project_id": project_id,
                "short_id": short_id,
                "assigned_to_user_id": owner.assignee_user_id if owner else None,
                "title": event.group.title,
                "culprit": event.group.culprit,
                "level": event.level,
                "platform": event.platform,
                "type": event.group.type,
                "meta": event.group.metadata,
                "first_seen": event.timestamp,
                "last_seen": event.timestamp,
                "first_release": event.release,
                "last_release": event.release,
            }
            for short_id, (event, owner) in enumerate(candidates, first_id)
        ]
        created = await self._session.execute(
            insert(Issue).returning(Issue.short_id, Issue.id),
            rows,
            execution_options={"render_nulls": True},
        )
        ids = {short_id: issue_id for short_id, issue_id in created}
        mapping = {
            (project_id, event.group.hash): ids[short_id]
            for short_id, (event, _) in enumerate(candidates, first_id)
        }
        team_assignments = [
            {"issue_id": ids[short_id], "project_id": project_id, "team_id": owner.assignee_team_id}
            for short_id, (_, owner) in enumerate(candidates, first_id)
            if owner is not None and owner.assignee_team_id is not None
        ]
        if team_assignments:
            await self._session.execute(insert(IssueTeamAssignment), team_assignments)
        fingerprints = [
            {"project_id": project_id, "hash": digest, "issue_id": issue_id}
            for (_, digest), issue_id in mapping.items()
        ]
        await self._session.execute(insert(IssueFingerprint), fingerprints)
        await self._session.execute(
            insert(FingerprintRoute),
            [
                {"project_id": project_id, "hash": digest, "revision": uuid4()}
                for _, digest in mapping
            ],
        )
        return mapping

    async def reopen_issue(self, issue_id: int, meta: dict[str, Any]) -> None:
        await self._session.execute(
            update(Issue)
            .where(Issue.id == issue_id)
            .values(status="unresolved", resolved_in_release=None, meta=meta)
        )

    async def first_seen_releases(
        self, organization_id: int, versions: set[str]
    ) -> dict[str, tuple[datetime, int]]:
        if not versions:
            return {}
        rows = await self._session.execute(
            select(Release.version, Release.date_created, Release.id).where(
                Release.organization_id == organization_id, Release.version.in_(versions)
            )
        )
        return {version: (first_seen, release_id) for version, first_seen, release_id in rows}

    def enqueue_notification(
        self, project: Project, issue_id: int, kind: str, event: Normalized
    ) -> None:
        from erivo.domains.alerts.models import NotificationTrigger

        config = project.settings.get("scrub")
        scrubber = Scrubber(cast("dict[str, Any]", config) if isinstance(config, dict) else None)
        fields = scrubber.scrub(
            {"level": event.level, "environment": event.environment, "tags": event.tags}
        )
        self._session.add(
            NotificationTrigger(
                outbox=NotificationOutbox(project_id=project.id, issue_id=issue_id, kind=kind),
                level=fields["level"],
                environment=fields["environment"],
                tags=fields["tags"] if isinstance(fields["tags"], dict) else {},
            )
        )

    async def update_issues(
        self, groups: dict[int, list[Normalized]]
    ) -> dict[int, tuple[str, dict[str, Any]]]:
        # Lock in the same order as triage before reading status and writing counters.
        # The locks protect sampling and notification decisions until commit.
        states: dict[int, tuple[str, dict[str, Any]]] = {}
        for ids in batched(sorted(groups), 500, strict=False):
            query = (
                select(Issue.id, Issue.status, Issue.meta)
                .where(Issue.id.in_(ids))
                .order_by(Issue.id)
            )
            result = await self._session.execute(query.with_for_update())
            states.update({issue_id: (status, meta) for issue_id, status, meta in result})
        if len(states) != len(groups):
            raise LookupError("issue not found")
        if not states:
            return states

        rows: list[dict[str, Any]] = []
        for issue_id in states:
            events = groups[issue_id]
            latest = max(events, key=lambda event: event.timestamp)
            rows.append(
                {
                    "target_id": issue_id,
                    "increment": len(events),
                    "earliest": min(event.timestamp for event in events),
                    "latest": latest.timestamp,
                    "latest_level": latest.level,
                    "latest_release": latest.release,
                }
            )
        last = bindparam("latest", type_=Issue.last_seen.type)
        newer = last >= Issue.last_seen
        statement = (
            update(cast("Table", Issue.__table__))
            .where(Issue.id == bindparam("target_id"))
            .values(
                times_seen=Issue.times_seen + bindparam("increment"),
                first_seen=func.least(
                    Issue.first_seen, bindparam("earliest", type_=Issue.first_seen.type)
                ),
                last_seen=func.greatest(Issue.last_seen, last),
                level=case(
                    (newer, bindparam("latest_level", type_=Issue.level.type)), else_=Issue.level
                ),
                last_release=case(
                    (
                        newer,
                        func.coalesce(
                            bindparam("latest_release", type_=Issue.last_release.type),
                            Issue.last_release,
                        ),
                    ),
                    else_=Issue.last_release,
                ),
            )
        )
        await self._session.execute(statement, rows)
        return states

    async def persist_buckets(self, groups: dict[int, list[Normalized]]) -> None:
        buckets = Counter(
            (issue_id, event.hour) for issue_id, events in groups.items() for event in events
        )
        if not buckets:
            return
        rows = [
            {"issue_id": issue_id, "bucket": hour, "count": count}
            for (issue_id, hour), count in sorted(buckets.items())
        ]
        statement = insert_for(self._session, IssueStatBucket.__table__)
        statement = statement.on_conflict_do_update(
            index_elements=[IssueStatBucket.issue_id, IssueStatBucket.bucket],
            set_={"count": IssueStatBucket.count + statement.excluded.count},
        )
        await self._session.execute(statement, rows)

    async def stored_counts(
        self, groups: dict[int, list[Normalized]]
    ) -> dict[tuple[int, datetime], int]:
        by_hour: defaultdict[datetime, set[int]] = defaultdict(set)
        for issue_id, events in groups.items():
            for event in events:
                by_hour[event.receive_hour].add(issue_id)

        counts: dict[tuple[int, datetime], int] = {}
        for hour, issue_ids in by_hour.items():
            for ids in batched(issue_ids, 500, strict=False):
                query = (
                    select(Event.issue_id, func.count())
                    .where(
                        Event.issue_id.in_(ids),
                        Event.received_at >= hour,
                        Event.received_at < hour + timedelta(hours=1),
                    )
                    .group_by(Event.issue_id)
                )
                for issue_id, count in await self._session.execute(query):
                    counts[issue_id, hour] = count
        return counts

    async def known_tags(
        self, keys: tuple[tuple[int, str], ...]
    ) -> dict[tuple[int, str], set[str]]:
        statement = select(IssueTagValue.issue_id, IssueTagValue.key, IssueTagValue.value).where(
            tuple_(IssueTagValue.issue_id, IssueTagValue.key).in_(keys)
        )
        known: defaultdict[tuple[int, str], set[str]] = defaultdict(set)
        for issue_id, key, value in await self._session.execute(statement):
            known[issue_id, key].add(value)
        return known

    async def upsert_tags(self, rows: list[dict[str, Any]]) -> None:
        statement = insert_for(self._session, IssueTagValue.__table__)
        statement = statement.on_conflict_do_update(
            index_elements=[
                IssueTagValue.issue_id,
                IssueTagValue.key,
                IssueTagValue.value,
            ],
            set_={
                "count": IssueTagValue.count + statement.excluded.count,
                "first_seen": func.least(
                    IssueTagValue.first_seen,
                    statement.excluded.first_seen,
                ),
                "last_seen": func.greatest(
                    IssueTagValue.last_seen,
                    statement.excluded.last_seen,
                ),
            },
        )
        await self._session.execute(statement, rows)

    async def insert_occurrences(
        self, groups: dict[int, list[Normalized]], projects: dict[int, Project]
    ) -> None:
        # Preparation precedes project locking. Apply the current PII rules even
        # if a settings edit committed between preparation and reservation.
        scrubbers: dict[int, Scrubber] = {}
        rows: list[dict[str, Any]] = []
        for issue_id, events in groups.items():
            for event in events:
                project_id = event.entry.project_id
                if project_id not in scrubbers:
                    config = projects[project_id].settings.get("scrub")
                    scrubbers[project_id] = Scrubber(
                        cast("dict[str, Any]", config) if isinstance(config, dict) else None
                    )
                fields = scrubbers[project_id].scrub(
                    {
                        "level": event.level,
                        "platform": event.platform,
                        "release": event.release,
                        "environment": event.environment,
                        "tags": event.tags,
                    }
                )
                if not isinstance(fields["tags"], dict):
                    fields["tags"] = {}
                rows.append(
                    {
                        "project_id": project_id,
                        "event_id": event.event_id,
                        "issue_id": issue_id,
                        "timestamp": event.timestamp,
                        "received_at": event.received,
                        **fields,
                    }
                )
        if rows:
            await self._session.execute(insert(cast("Table", IssueOccurrence.__table__)), rows)
            await self._session.execute(
                insert(cast("Table", FingerprintOccurrence.__table__)),
                [
                    {
                        "project_id": event.entry.project_id,
                        "event_id": event.event_id,
                        "hash": event.group.hash,
                        "strategy": event.group.metadata["groupingStrategy"],
                    }
                    for events in groups.values()
                    for event in events
                ],
            )

    async def copy_events(self, records: list[EventRecord]) -> None:
        if not records:
            return
        if is_sqlite(self._session):
            rows = [record._asdict() for record in records]
            await self._session.execute(
                insert_for(self._session, Event).values(rows).on_conflict_do_nothing()
            )
            return
        raw = await (await self._session.connection()).get_raw_connection()
        driver = cast("Any", raw.driver_connection)
        await driver.copy_records_to_table(
            "events",
            records=records,
            columns=EventRecord._fields,
        )

    async def insert_attachments(
        self,
        attachments: list[tuple[Entry, str]],
    ) -> None:
        if not attachments:
            return
        rows = [
            {
                "project_id": entry.project_id,
                "event_id": UUID(entry.event_id),
                "stream_id": entry.delivery_id,
                "name": entry.filename,
                "storage_key": key,
                "size": len(entry.payload),
            }
            for entry, key in attachments
        ]
        await self._session.execute(
            insert_for(self._session, Attachment).values(rows).on_conflict_do_nothing()
        )

    async def persist_releases_outcomes(
        self,
        events: list[Normalized],
        projects: dict[int, Project],
    ) -> None:
        releases = {
            (
                projects[event.entry.project_id].organization_id,
                event.release,
                event.entry.project_id,
            )
            for event in events
            if event.release
        }
        for organization_id, version, project_id in sorted(
            releases,
            key=lambda item: (item[0], item[1], item[2]),
        ):
            release = await self._session.scalar(
                insert_for(self._session, Release)
                .values(organization_id=organization_id, version=version)
                .on_conflict_do_nothing()
                .returning(Release.id)
            )
            if release is None:
                release = await self._session.scalar(
                    select(Release.id).where(
                        Release.organization_id == organization_id,
                        Release.version == version,
                    )
                )
            if release is not None:
                await self._session.execute(
                    insert_for(self._session, ReleaseProject)
                    .values(release_id=release, project_id=project_id)
                    .on_conflict_do_nothing()
                )

        counts = Counter((event.entry.project_id, event.receive_hour) for event in events)
        if counts:
            rows = [
                {
                    "project_id": project_id,
                    "bucket": hour,
                    "category": "error",
                    "outcome": "accepted",
                    "reason": "",
                    "count": count,
                }
                for (project_id, hour), count in sorted(counts.items())
            ]
            statement = insert_for(self._session, Outcome).values(rows)
            statement = statement.on_conflict_do_update(
                index_elements=[
                    Outcome.project_id,
                    Outcome.bucket,
                    Outcome.category,
                    Outcome.outcome,
                    Outcome.reason,
                ],
                set_={"count": Outcome.count + statement.excluded.count},
            )
            await self._session.execute(statement)
