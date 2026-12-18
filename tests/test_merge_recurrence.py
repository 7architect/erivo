from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import orjson
import pytest
from sqlalchemy import select

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.models import NotificationOutbox
from erivo.domains.events.models import Event, EventReceipt
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import (
    Issue,
    IssueFingerprint,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
)
from erivo.domains.issues.service import IssueService
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'merge.db'}",
        VALKEY_URL="",
        STORE_PER_ISSUE_HOURLY=1,
    )
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add_all(
                [Organization(id=i, name=f"Org {i}", slug=f"org-{i}") for i in (1, 2)]
                + [User(id=i, email=f"user{i}@example.com", password_hash="unused") for i in (1, 2)]
            )
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="One", slug="one"),
                    Project(id=2, organization_id=1, name="Two", slug="two"),
                    Project(id=3, organization_id=2, name="Three", slug="three"),
                    Membership(organization_id=1, user_id=1, role="manager"),
                    Membership(organization_id=1, user_id=2, role="member"),
                ]
            )
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            database,
            ValkeyStreamBuffer(redis, "test", 20),
            storage,
            Symbolicator(database, storage, settings),
            redis,
            settings,
        )
        yield database, redis, pipeline, IssueService(database, redis)
    finally:
        await database.dispose()
        await redis.aclose()


def event(project_id, fingerprint, user, timestamp):
    return Entry(
        project_id,
        "event",
        uuid4().hex,
        int(timestamp.timestamp() * 1000),
        "",
        orjson.dumps(
            {
                "message": fingerprint,
                "fingerprint": [fingerprint],
                "user": {"id": user},
                "tags": {"stage": "test"},
            }
        ),
    )


async def test_merge_keeps_grouping_on_recurrence_and_counts_replay_once(resources):
    database, redis, pipeline, service = resources
    manager = AuthenticatedUser(1, "user1@example.com", False, 1, ["event:write"])
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    first_a = event(1, "a", "shared", base + timedelta(seconds=1))
    sampled_a = event(1, "a", "only-a", base + timedelta(seconds=2))
    first_b = event(1, "b", "shared", base)
    sampled_b = event(1, "b", "only-b", base + timedelta(seconds=2))
    await pipeline.persist_batch([first_a, sampled_a, first_b, sampled_b])
    async with database.session() as session:
        target_id, source_id = [
            issue.id for issue in await session.scalars(select(Issue).order_by(Issue.title))
        ]
    comment, _ = await service.add_comment(manager, source_id, "Keep this comment", "org-1")
    await service.refresh_user_counts()

    merged = await service.merge(manager, "org-1", target_id, [source_id, source_id])
    assert (merged.id, merged.count) == (str(target_id), "4")
    assert await redis.pttl(f"users:{target_id}") > 0

    recurrence = event(1, "b", "new-user", base + timedelta(seconds=3))
    await pipeline.persist_batch([sampled_b, recurrence, recurrence])
    await pipeline.persist_batch([recurrence])
    await service.refresh_user_counts()
    async with database.session() as session:
        issue = (await session.scalars(select(Issue))).one()
        assert (issue.id, issue.times_seen, issue.user_count) == (target_id, 5, 4)
        assert issue.first_seen.replace(tzinfo=UTC) == base
        assert issue.last_seen.replace(tzinfo=UTC) == base + timedelta(seconds=3)
        assert list(await session.scalars(select(IssueFingerprint.issue_id))) == [target_id] * 2
        assert list(await session.scalars(select(IssueStatBucket.count))) == [5]
        tag = (await session.scalars(select(IssueTagValue))).one()
        assert (tag.issue_id, tag.key, tag.value, tag.count) == (target_id, "stage", "test", 5)
        assert tag.first_seen == issue.first_seen and tag.last_seen == issue.last_seen
        events = (await session.scalars(select(Event))).all()
        assert {stored.event_id.hex: stored.issue_id for stored in events} == {
            first_a.event_id: target_id,
            first_b.event_id: target_id,
        }
        assert list(await session.scalars(select(IssueOccurrence.issue_id))) == [target_id] * 5
        assert len((await session.scalars(select(EventReceipt))).all()) == 5
        assert list(await session.scalars(select(NotificationOutbox.issue_id))) == [target_id] * 2
    assert [row.id for row, _ in await service.comments(manager, target_id, "org-1")] == [
        comment.id
    ]


async def test_invalid_merge_leaves_sources_unchanged(resources):
    database, _, pipeline, service = resources
    manager = AuthenticatedUser(1, "user1@example.com", False, 1, ["event:write"])
    member = AuthenticatedUser(2, "user2@example.com", False, 2, ["event:write"])
    now = datetime.now(UTC)
    await pipeline.persist_batch([event(i, "same", "shared", now) for i in (1, 2, 3)])
    async with database.session() as session:
        target_id, same_org_id, foreign_id = await session.scalars(
            select(Issue.id).order_by(Issue.project_id)
        )

    for user, target, sources, status, code in (
        (member, target_id, [same_org_id], 403, "forbidden"),
        (manager, target_id, [], 400, "invalid_merge"),
        (manager, target_id, [target_id], 400, "invalid_merge"),
        (manager, target_id, [same_org_id], 400, "cross_project_merge"),
        (manager, target_id, [foreign_id], 404, "not_found"),
        (manager, foreign_id, [target_id], 404, "not_found"),
    ):
        with pytest.raises(DomainError) as error:
            await service.merge(user, "org-1", target, sources)
        assert (error.value.status, error.value.code) == (status, code)

    async with database.session() as session:
        assert list(
            await session.scalars(
                select(IssueFingerprint.issue_id).order_by(IssueFingerprint.project_id)
            )
        ) == [target_id, same_org_id, foreign_id]
        assert list(await session.scalars(select(Issue.times_seen))) == [1, 1, 1]


@pytest.mark.parametrize("replacement_project", [1, 3], ids=["same-project", "other-org"])
async def test_merge_recurrence_after_sqlite_reuses_source_id(resources, replacement_project):
    database, _, pipeline, service = resources
    manager = AuthenticatedUser(1, "user1@example.com", False, 1, ["event:write"])
    now = datetime.now(UTC)
    # Persist the source last so SQLite can reuse its ID after the merge deletes it.
    await pipeline.persist_batch([event(1, "a", "a", now)])
    await pipeline.persist_batch([event(1, "b", "b", now)])
    async with database.session() as session:
        target_id, source_id = await session.scalars(select(Issue.id).order_by(Issue.id))

    await service.merge(manager, "org-1", target_id, [source_id])
    await pipeline.persist_batch([event(replacement_project, "c", "c", now)])
    async with database.session() as session:
        replacement = (await session.scalars(select(Issue).where(Issue.title == "c"))).one()
        assert (replacement.id, replacement.project_id) == (source_id, replacement_project)

    recurrence = event(1, "b", "new-user", now)
    await pipeline.persist_batch([recurrence])
    async with database.session() as session:
        counts = await session.execute(select(Issue.id, Issue.times_seen).order_by(Issue.id))
        assert counts.all() == [(target_id, 3), (source_id, 1)]
        occurrence = (
            await session.scalars(
                select(IssueOccurrence).where(IssueOccurrence.event_id == UUID(recurrence.event_id))
            )
        ).one()
        assert (occurrence.project_id, occurrence.issue_id) == (1, target_id)
