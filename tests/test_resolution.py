import asyncio
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import orjson
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.models import NotificationOutbox, NotificationTrigger
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue
from erivo.domains.issues.repository import IssueRepository
from erivo.domains.issues.schemas import IssueUpdate
from erivo.domains.issues.service import IssueService
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release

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


def event(release=None, *, fingerprint="issue", received=None, environment="test"):
    received = received or datetime.now(UTC)
    return Entry(
        1,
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
    ],
)
def test_invalid_options(body):
    with pytest.raises(ValidationError):
        IssueUpdate.model_validate(body)
