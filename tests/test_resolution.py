import asyncio
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import orjson
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.models import NotificationOutbox, NotificationTrigger
from erivo.domains.events.models import Event
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue
from erivo.domains.issues.repository import IssueRepository
from erivo.domains.issues.schemas import IssueUpdate
from erivo.domains.issues.search import IssueFilters
from erivo.domains.issues.service import IssueService
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release, ReleaseProject

USER = AuthenticatedUser(1, "user@example.com", False, 1, ["event:write"])


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'resolution.db'}", VALKEY_URL=""
    )
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add_all(
                [
                    Organization(id=1, name="Org", slug="org"),
                    User(id=1, email=USER.email, password_hash="unused"),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="One", slug="one"),
                    Membership(organization_id=1, user_id=1, role="manager"),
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
        yield database, pipeline, IssueService(database, redis)
    finally:
        await database.dispose()
        await redis.aclose()


def event(
    release=None, *, fingerprint="issue", received=None, environment="test", actor=None, project=1
):
    received = received or datetime.now(UTC)
    return Entry(
        project,
        "event",
        uuid4().hex,
        int(received.timestamp() * 1000),
        "",
        orjson.dumps(
            {
                "exception": {"values": [{"type": "ValueError", "value": "Keep this metadata"}]},
                "fingerprint": [fingerprint],
                "release": release,
                "environment": environment,
                "tags": {"source": environment},
                "user": {"id": actor} if actor else None,
            }
        ),
    )


async def issues_by_first_release(database):
    async with database.session() as session:
        rows = await session.execute(select(Issue.first_release, Issue.id))
        return {release: issue_id for release, issue_id in rows}


async def regressions(database):
    async with database.session() as session:
        return list(
            await session.scalars(
                select(NotificationTrigger)
                .join(NotificationOutbox)
                .where(NotificationOutbox.kind == "regression")
            )
        )


async def test_release_resolution_uses_first_appearance_and_trigger_in_mixed_batch(resources):
    database, pipeline, service = resources
    await pipeline.persist_batch([event("zz-old"), event("aa-older", fingerprint="other")])
    issues = await issues_by_first_release(database)
    issue_id = issues["zz-old"]
    original = (await service.get(USER, issue_id)).metadata
    assert original
    resolved = await service.update(
        USER, issue_id, IssueUpdate(status="resolved", resolveInNextRelease=True)
    )
    assigned = await service.update(USER, issue_id, IssueUpdate(assignedTo="1"))
    assert assigned.metadata == resolved.metadata

    await pipeline.persist_batch([event("zz-old"), event("aa-older"), event()])
    kept = await service.get(USER, issue_id)
    assert (kept.status, kept.count, kept.metadata) == ("resolved", "4", resolved.metadata)
    assert not await regressions(database)

    # A release already registered in the organization can still be new for this issue.
    # Force the same-second precision of SQLite's generated date_created.
    cutoff = datetime.fromisoformat(resolved.metadata["statusDetails"]["resolvedAt"])
    async with database.transaction() as session:
        session.add(
            Release(organization_id=1, version="00-new", date_created=cutoff.replace(microsecond=0))
        )
    incoming = [event("zz-old"), event("00-new", environment="trigger"), event()]
    await pipeline.persist_batch(incoming)
    await pipeline.persist_batch(incoming)
    reopened = await service.get(USER, issue_id)
    assert (reopened.status, reopened.count, reopened.metadata) == ("unresolved", "7", original)
    [trigger] = await regressions(database)
    assert trigger.environment == "trigger"
    assert trigger.tags["source"] == "trigger"
    other = await service.get(USER, issues["aa-older"])
    assert (other.status, other.count) == ("unresolved", "1")


async def test_bulk_timed_ignore_delayed_events_and_plain_status(resources):
    database, pipeline, service = resources
    await pipeline.persist_batch([event("main"), event("other", fingerprint="other")])
    issues = await issues_by_first_release(database)
    first, second = issues["main"], issues["other"]
    deadline = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)
    results = await service.bulk_update(
        USER,
        [second, first, second],
        IssueUpdate(
            status="ignored",
            ignoreUntil=deadline.astimezone(timezone(timedelta(hours=3))),
        ),
    )
    assert [row.id for row in results] == [str(issue_id) for issue_id in sorted([first, second])]
    assert all(
        row.metadata["statusDetails"] == {"ignoreUntil": deadline.isoformat()} for row in results
    )
    await pipeline.persist_batch([event(received=deadline - timedelta(seconds=1))])
    delayed = await service.get(USER, first)
    assert (delayed.status, delayed.count) == ("ignored", "2")

    permanent = await service.update(USER, second, IssueUpdate(status="ignored"))
    assert "statusDetails" not in permanent.metadata
    await pipeline.persist_batch(
        [event(received=deadline), event(fingerprint="other", received=deadline)]
    )
    reopened = await service.get(USER, first)
    assert reopened.status == "unresolved"
    assert "statusDetails" not in reopened.metadata
    assert (await service.get(USER, second)).status == "ignored"
    assert not await regressions(database)

    await service.bulk_update(
        USER, [first, second], IssueUpdate(status="resolved", resolveInNextRelease=True)
    )
    plain = await service.update(USER, first, IssueUpdate(status="resolved"))
    assert "statusDetails" not in plain.metadata
    await pipeline.persist_batch([event(), event(fingerprint="other")])
    assert (await service.get(USER, first)).status == "unresolved"
    assert (await service.get(USER, second)).status == "resolved"
    assert len(await regressions(database)) == 1


async def test_concurrent_resolution_and_repeats_notify_once(resources, monkeypatch):
    database, pipeline, service = resources
    await pipeline.persist_batch([event("old")])
    async with database.session() as session:
        [issue_id] = await session.scalars(select(Issue.id))
    locked = asyncio.Event()
    proceed = asyncio.Event()
    lock = IssueRepository.lock_update_metadata

    async def hold_lock(repository, identifier):
        result = await lock(repository, identifier)
        locked.set()
        await proceed.wait()
        return result

    monkeypatch.setattr(IssueRepository, "lock_update_metadata", hold_lock)
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        tasks.create_task(
            service.update(
                USER, issue_id, IssueUpdate(status="resolved", resolveInNextRelease=True)
            )
        )
        await locked.wait()
        tasks.create_task(pipeline.persist_batch([event("new")]))
        tasks.create_task(pipeline.persist_batch([event("new")]))
        await asyncio.sleep(0)
        proceed.set()
    issue = await service.get(USER, issue_id)
    assert (issue.status, issue.count) == ("unresolved", "3")
    assert "statusDetails" not in issue.metadata
    assert len(await regressions(database)) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"status": "ignored", "resolveInNextRelease": True},
        {"status": "resolved", "ignoreUntil": "2026-12-18T12:00:00Z"},
        {"status": "ignored", "ignoreUntil": "2026-12-18T12:00:00"},
        {"status": "resolved", "ignoreCount": 2},
        {"status": "ignored", "ignoreUserCount": 0},
        {"status": "ignored", "ignoreCount": True},
        {"status": "resolved", "resolveInRelease": "v1", "resolveInCommit": "sha"},
        {"status": "resolved", "resolveInCommit": "sha\x00"},
        {"priority": "urgent"},
    ],
)
def test_invalid_options(body):
    with pytest.raises(ValidationError):
        IssueUpdate.model_validate(body)


async def test_priority_single_bulk_and_search(resources):
    database, pipeline, service = resources
    await pipeline.persist_batch([event("main"), event("other", fingerprint="other")])
    issues = await issues_by_first_release(database)
    first, second = issues["main"], issues["other"]
    assert (await service.get(USER, first)).priority == "medium"
    defaults = await service.list_issues(USER, "org", IssueFilters(query="priority:medium"))
    assert {int(item.id) for item in defaults.items} == {first, second}
    await service.bulk_update(USER, [first, second], IssueUpdate(priority="low"), "org")
    edited = await service.update(USER, first, IssueUpdate(priority="high", status="ignored"))
    assert (edited.priority, edited.status) == ("high", "ignored")
    for query, expected in (
        ("priority:high environment:test", first),
        ("!priority:high priority:low", second),
        ("is:ignored priority:high", first),
    ):
        page = await service.list_issues(USER, "org", IssueFilters(query=query))
        assert [int(item.id) for item in page.items] == [expected]
    assert not (await service.list_issues(USER, "org", IssueFilters(query="priority:medium"))).items
    assert await service.filter_values(USER, "org", None, "priority") == ["high", "medium", "low"]


async def test_snooze_counts_unsampled_events_and_distinct_users_after_action(resources):
    database, pipeline, service = resources
    async with database.transaction() as session:
        project = await session.get(Project, 1)
        project.settings = {"store_per_issue_hourly": 1}
    received = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    initial = [
        event("users", actor="alice", received=received),
        event("events", fingerprint="events", received=received),
    ]
    await pipeline.persist_batch(initial)
    ids = await issues_by_first_release(database)
    users_id, events_id = ids["users"], ids["events"]
    await service.update(
        USER, users_id, IssueUpdate(status="ignored", ignoreUserCount=2, ignoreCount=10)
    )
    await service.update(USER, events_id, IssueUpdate(status="ignored", ignoreCount=2))
    delivered = [
        event(actor="alice", received=received),
        event(actor="alice", received=received),
        event(actor="too-old", received=datetime.now(UTC) - timedelta(minutes=1)),
        event(received=received),
        event(fingerprint="events", received=received),
    ]
    await pipeline.persist_batch(delivered)
    await pipeline.persist_batch(delivered)
    assert (await service.get(USER, events_id)).status == "ignored"
    changed = await service.update(USER, users_id, IssueUpdate(priority="high"))
    assert changed.status == "ignored"
    assert changed.status_details == {"ignoreUserCount": 2, "ignoreCount": 10}
    assert "_triage" not in changed.metadata

    await pipeline.persist_batch(
        [event(actor="bob", received=received), event(fingerprint="events", received=received)]
    )
    users = await service.get(USER, users_id)
    assert (users.priority, users.status, users.status_details) == ("high", "unresolved", {})
    assert (await service.get(USER, events_id)).status == "unresolved"
    assert not await regressions(database)
    async with database.session() as session:
        assert await session.scalar(select(func.count()).where(Event.issue_id == events_id)) == 1


async def test_named_release_resolution_validates_project_and_reopens_at_target(resources):
    database, pipeline, service = resources
    await pipeline.persist_batch([event("old")])
    async with database.transaction() as session:
        session.add(Project(id=2, organization_id=1, name="Two", slug="two"))
    await pipeline.persist_batch([event("other", project=2)])
    ids = await issues_by_first_release(database)
    cutoff = datetime.now(UTC) + timedelta(minutes=1)
    async with database.transaction() as session:
        for version, offset in [("prev-fix", 0), ("target", 1), ("newer", 2)]:
            release = Release(
                organization_id=1,
                version=version,
                ref="sha" if version != "newer" else "sha2",
                date_created=cutoff + timedelta(seconds=offset),
            )
            session.add(release)
            await session.flush()
            session.add(ReleaseProject(release_id=release.id, project_id=1))

    for body in (
        IssueUpdate(status="resolved", priority="high", resolveInRelease="target"),
        IssueUpdate(status="resolved", priority="high", resolveInCommit="sha"),
    ):
        with pytest.raises(DomainError, match="No matching release"):
            await service.bulk_update(USER, [ids["old"], ids["other"]], body, "org")
        original = await service.get(USER, ids["old"])
        assert (original.status, original.priority) == ("unresolved", "medium")

    issue = await service.update(
        USER, ids["old"], IssueUpdate(status="resolved", resolveInCommit="sha")
    )
    assert issue.status_details == {"resolveInCommit": "sha", "resolveInRelease": "target"}
    await pipeline.persist_batch([event("prev-fix"), event()])
    assert (await service.get(USER, ids["old"])).status == "resolved"
    await pipeline.persist_batch([event("prev-fix"), event("target", environment="at-fix")])
    assert (await service.get(USER, ids["old"])).status == "unresolved"

    issue = await service.update(
        USER, ids["old"], IssueUpdate(status="resolved", resolveInRelease="target")
    )
    assert issue.status_details == {"resolveInRelease": "target"}
    await pipeline.persist_batch([event("newer", environment="after-fix")])
    assert (await service.get(USER, ids["old"])).status_details == {}
    assert {row.environment for row in await regressions(database)} == {"at-fix", "after-fix"}
