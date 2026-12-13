from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from pydash import get as get_setting
from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import insert_for, is_sqlite
from erivo.domains.alerts.models import NotificationOutbox
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.ingest.buffer import Entry
from erivo.domains.issues.models import (
    Issue,
    IssueFingerprint,
    IssueStatBucket,
    IssueTagValue,
)
from erivo.domains.outcomes.models import Outcome
from erivo.domains.pipeline.normalize import Normalized
from erivo.domains.pipeline.sampling import allowed_count
from erivo.domains.projects.models import OwnershipRule, Project
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.releases.models import Release, ReleaseProject

IssueKey = tuple[int, bytes]
EventRecord = tuple[
    UUID,
    datetime,
    int,
    int,
    datetime,
    str,
    str,
    str | None,
    str | None,
    str | None,
    str,
    str | None,
    bytes,
]


class PipelineRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_projects(self, events: list[Normalized]) -> dict[int, Project]:
        return await ProjectRepository(self._session).lock_many(
            event.entry.project_id for event in events
        )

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
        statement = (
            insert_for(self._session, EventReceipt)
            .values(rows)
            .on_conflict_do_nothing()
            .returning(EventReceipt.project_id, EventReceipt.event_id)
        )
        inserted = await self._session.execute(statement)
        return {
            (row["project_id"], identities[row["project_id"], row["event_id"]].delivery_id)
            for row in inserted.mappings()
        }

    async def reserve_events(self, events: list[Normalized]) -> list[Normalized]:
        if not events:
            return []

        if is_sqlite(self._session):
            rows = [
                {
                    "project_id": event.entry.project_id,
                    "event_id": event.event_id,
                    "received_at": event.received,
                }
                for event in events
            ]
            statement = (
                insert_for(self._session, EventReceipt)
                .values(rows)
                .on_conflict_do_nothing()
                .returning(EventReceipt.project_id, EventReceipt.event_id)
            )
            accepted: Any = (await self._session.execute(statement)).all()
            keys = {(row[0], row[1]) for row in accepted}
            result: list[Normalized] = []
            for event in events:
                key = (event.entry.project_id, event.event_id)
                if key in keys:
                    result.append(event)
                    keys.remove(key)
            return result

        raw = await (await self._session.connection()).get_raw_connection()
        driver = cast("Any", raw.driver_connection)
        await driver.execute(
            "CREATE TEMP TABLE incoming_receipts("
            "project_id bigint,event_id uuid,received_at timestamptz"
            ") ON COMMIT DROP"
        )
        await driver.copy_records_to_table(
            "incoming_receipts",
            records=[(event.entry.project_id, event.event_id, event.received) for event in events],
        )
        accepted = await driver.fetch(
            "INSERT INTO event_receipts "
            "SELECT DISTINCT ON(project_id,event_id) project_id,event_id,received_at "
            "FROM incoming_receipts ORDER BY project_id,event_id,received_at "
            "ON CONFLICT DO NOTHING RETURNING project_id,event_id"
        )
        keys = {(row["project_id"], row["event_id"]) for row in accepted}
        result: list[Normalized] = []
        for event in events:
            key = (event.entry.project_id, event.event_id)
            if key in keys:
                result.append(event)
                keys.remove(key)
        return result

    async def resolve_issues(
        self,
        events: list[Normalized],
        cache: Any,
    ) -> tuple[dict[IssueKey, int], set[int]]:
        grouped: defaultdict[IssueKey, list[Normalized]] = defaultdict(list)
        for event in events:
            grouped[(event.entry.project_id, event.group.hash)].append(event)

        result: dict[IssueKey, int] = {}
        new: set[int] = set()
        for key in sorted(grouped):
            project_id, digest = key
            issue_id = cache.get(key)
            issue = await self._session.get(Issue, issue_id) if issue_id is not None else None
            if issue is None:
                statement = (
                    select(Issue)
                    .join(IssueFingerprint, IssueFingerprint.issue_id == Issue.id)
                    .where(
                        IssueFingerprint.project_id == project_id,
                        IssueFingerprint.hash == digest,
                    )
                )
                issue = await self._session.scalar(statement)
            if issue is None:
                issue = await self._create_issue(grouped[key][0])
                new.add(issue.id)
            result[key] = issue.id
        return result, new

    async def _create_issue(
        self,
        event: Normalized,
    ) -> Issue:
        counter = await ProjectRepository(self._session).next_issue_counter(event.entry.project_id)
        group = event.group
        issue = Issue(
            project_id=event.entry.project_id,
            short_id=counter,
            title=group.title,
            culprit=group.culprit,
            level=event.level,
            platform=event.platform,
            type=group.type,
            meta=group.metadata,
            first_seen=event.timestamp,
            last_seen=event.timestamp,
            first_release=event.release,
            last_release=event.release,
        )
        self._session.add(issue)
        await self._session.flush()
        owner = await self._match_owner(event)
        if owner is not None:
            issue.assigned_to_user_id = owner
        self._session.add(
            IssueFingerprint(
                project_id=event.entry.project_id,
                hash=group.hash,
                issue_id=issue.id,
            )
        )
        return issue

    async def _match_owner(self, event: Normalized) -> int | None:
        statement = (
            select(OwnershipRule)
            .where(
                OwnershipRule.project_id == event.entry.project_id,
                OwnershipRule.is_active.is_(True),
            )
            .order_by(OwnershipRule.id)
        )
        rules = list((await self._session.scalars(statement)).all())
        for rule in rules:
            pattern = rule.pattern
            if rule.matcher == "transaction":
                value = event.transaction or ""
            elif rule.matcher == "path":
                value = str(event.group.metadata.get("filename") or event.group.culprit)
            elif rule.matcher == "culprit":
                value = event.group.culprit
            elif rule.matcher == "title":
                value = event.group.title
            else:
                key, _, expected = pattern.partition(":")
                value = event.tags.get(key, "")
                pattern = expected
            if fnmatch(value, pattern):
                return rule.assignee_user_id
        return None

    async def persist_aggregates(
        self,
        groups: dict[int, list[Normalized]],
        new: set[int],
        projects: dict[int, Project],
        store_per_issue_hourly: int,
        tag_values_per_key_cap: int,
    ) -> tuple[list[EventRecord], list[dict[str, Any]]]:
        records: list[EventRecord] = []
        changes: list[dict[str, Any]] = []

        for issue_id, events in sorted(groups.items()):
            latest = max(events, key=lambda event: event.timestamp)
            first = min(event.timestamp for event in events)
            status = await self._update_issue(issue_id, events, first, latest)
            kind = None
            if issue_id in new:
                kind = "new_issue"
            elif status == "resolved":
                await self._session.execute(
                    update(Issue)
                    .where(Issue.id == issue_id, Issue.status == "resolved")
                    .values(status="unresolved", resolved_in_release=None)
                )
                kind = "regression"
            if kind is not None:
                self._session.add(
                    NotificationOutbox(
                        project_id=latest.entry.project_id,
                        issue_id=issue_id,
                        kind=kind,
                    )
                )

            changes.append(
                {
                    "id": str(issue_id),
                    "projectId": str(latest.entry.project_id),
                    "type": "issue.created" if issue_id in new else "issue.updated",
                    "count": len(events),
                }
            )
            await self.persist_tags(
                issue_id,
                events,
                tag_values_per_key_cap,
            )
            await self._persist_buckets(issue_id, events)
            records.extend(
                await self._sample_events(
                    issue_id,
                    events,
                    projects[latest.entry.project_id],
                    store_per_issue_hourly,
                    issue_id in new and not any(record[3] == issue_id for record in records),
                )
            )
        return records, changes

    async def _update_issue(
        self,
        issue_id: int,
        events: list[Normalized],
        first: datetime,
        latest: Normalized,
    ) -> str:
        release_value = (
            func.coalesce(latest.release, Issue.last_release)
            if latest.release is not None
            else Issue.last_release
        )
        statement = (
            update(Issue)
            .where(Issue.id == issue_id)
            .values(
                times_seen=Issue.times_seen + len(events),
                first_seen=func.least(Issue.first_seen, first),
                last_seen=func.greatest(Issue.last_seen, latest.timestamp),
                level=case(
                    (latest.timestamp >= Issue.last_seen, latest.level),
                    else_=Issue.level,
                ),
                last_release=case(
                    (latest.timestamp >= Issue.last_seen, release_value),
                    else_=Issue.last_release,
                ),
            )
            .returning(Issue.status)
        )
        status = await self._session.scalar(statement)
        if status is None:
            raise LookupError("issue not found")
        return status

    async def _persist_buckets(
        self,
        issue_id: int,
        events: list[Normalized],
    ) -> None:
        buckets = Counter(event.hour for event in events)
        if not buckets:
            return
        statement = insert_for(self._session, IssueStatBucket).values(
            [
                {"issue_id": issue_id, "bucket": hour, "count": count}
                for hour, count in sorted(buckets.items())
            ]
        )
        statement = statement.on_conflict_do_update(
            index_elements=[IssueStatBucket.issue_id, IssueStatBucket.bucket],
            set_={"count": IssueStatBucket.count + statement.excluded.count},
        )
        await self._session.execute(statement)

    async def _sample_events(
        self,
        issue_id: int,
        events: list[Normalized],
        project: Project,
        store_per_issue_hourly: int,
        is_new: bool,
    ) -> list[EventRecord]:
        by_hour: defaultdict[datetime, list[Normalized]] = defaultdict(list)
        for event in events:
            by_hour[event.receive_hour].append(event)

        limit = store_per_issue_hourly
        configured = get_setting(project.settings, "store_per_issue_hourly", None)
        if configured is not None:
            limit = int(configured)

        records: list[EventRecord] = []
        for hour, items in sorted(by_hour.items()):
            previous = await self._session.scalar(
                select(func.count())
                .select_from(Event)
                .where(
                    Event.issue_id == issue_id,
                    Event.received_at >= hour,
                    Event.received_at < _next_hour(hour),
                )
            )
            count = allowed_count(previous or 0, len(items), limit, is_new)
            records.extend(_event_record(event, issue_id) for event in items[:count])
        return records

    async def persist_tags(
        self,
        issue_id: int,
        events: list[Normalized],
        cap: int,
    ) -> None:
        values: defaultdict[tuple[str, str], list[datetime]] = defaultdict(list)
        for event in events:
            for key, value in event.tags.items():
                values[(key, value)].append(event.timestamp)
        if not values:
            return

        existing = (
            await self._session.execute(
                select(IssueTagValue.key, IssueTagValue.value).where(
                    IssueTagValue.issue_id == issue_id
                )
            )
        ).all()
        known = {(row[0], row[1]) for row in existing}
        counts = Counter(key for key, _value in known)

        rows: list[dict[str, Any]] = []
        for (key, value), times in sorted(values.items()):
            if (key, value) not in known:
                if counts[key] >= cap:
                    continue
                counts[key] += 1
            rows.append(
                {
                    "issue_id": issue_id,
                    "key": key,
                    "value": value,
                    "count": len(times),
                    "first_seen": min(times),
                    "last_seen": max(times),
                }
            )
        if not rows:
            return

        statement = insert_for(self._session, IssueTagValue).values(rows)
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
        await self._session.execute(statement)

    async def copy_events(self, records: list[EventRecord]) -> None:
        if not records:
            return
        if is_sqlite(self._session):
            columns = (
                "event_id",
                "received_at",
                "project_id",
                "issue_id",
                "timestamp",
                "level",
                "platform",
                "release",
                "environment",
                "transaction",
                "title",
                "user_key",
                "payload",
            )
            rows = [dict(zip(columns, record, strict=True)) for record in records]
            await self._session.execute(
                insert_for(self._session, Event).values(rows).on_conflict_do_nothing()
            )
            return
        raw = await (await self._session.connection()).get_raw_connection()
        driver = cast("Any", raw.driver_connection)
        await driver.copy_records_to_table(
            "events",
            records=records,
            columns=[
                "event_id",
                "received_at",
                "project_id",
                "issue_id",
                "timestamp",
                "level",
                "platform",
                "release",
                "environment",
                "transaction",
                "title",
                "user_key",
                "payload",
            ],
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


def _event_record(event: Normalized, issue_id: int) -> EventRecord:
    return (
        event.event_id,
        event.received,
        event.entry.project_id,
        issue_id,
        event.timestamp,
        event.level,
        event.platform,
        event.release,
        event.environment,
        event.transaction,
        event.group.title,
        event.user_key,
        event.payload,
    )


def _next_hour(value: datetime) -> datetime:
    return value + timedelta(hours=1)
