from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import orjson
import pytest
from sqlalchemy import delete, func, select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.models import Event, EventReceipt
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import ProjectRepository


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'occurrences.sqlite'}",
        VALKEY_URL="",
        EVENT_RETENTION_DAYS=7,
        ISSUE_RETENTION_DAYS=10,
        STORE_PER_ISSUE_HOURLY=0,
    )
    database = Database(settings)
    await database.create_schema()
    redis = create_valkey("")
    try:
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="One", slug="one", retention_days=1),
                    Project(id=2, organization_id=1, name="Two", slug="two"),
                ]
            )
        storage = LocalStorage(str(tmp_path))
        yield (
            database,
            IngestPipelineService(
                database,
                ValkeyStreamBuffer(redis, "test", 10),
                storage,
                Symbolicator(database, storage, settings),
                redis,
                settings,
            ),
            settings,
        )
    finally:
        await database.dispose()
        await redis.aclose()


def error_entry(project_id=1, *, received=None, message="failure", **payload):
    received = received or datetime.now(UTC)
    return Entry(
        project_id,
        "event",
        uuid4().hex,
        int(received.timestamp() * 1000),
        "",
        orjson.dumps({"message": message, **payload}),
    )


async def test_retains_scrubbed_occurrences_without_payload_and_deduplicates(resources):
    database, pipeline, _ = resources
    first = error_entry(environment="dev")
    second = error_entry(
        platform="python",
        environment="prod",
        release="1.1",
        level="warning",
        tags={"region": "eu", "token": "must-not-be-persisted"},
    )
    await pipeline.persist_batch([first, second, second])
    await pipeline.persist_batch([second])

    async with database.session() as session:
        assert await session.scalar(select(Issue.times_seen)) == 2
        assert list(await session.scalars(select(Event.event_id))) == [UUID(first.event_id)]
        facts = {row.event_id: row for row in await session.scalars(select(IssueOccurrence))}
        assert set(facts) == {UUID(first.event_id), UUID(second.event_id)}
        stored = facts[UUID(second.event_id)]
        assert stored.project_id == 1
        assert stored.issue_id == facts[UUID(first.event_id)].issue_id
        assert (stored.environment, stored.release, stored.level, stored.platform) == (
            "prod",
            "1.1",
            "warning",
            "python",
        )
        assert stored.tags == {
            "region": "eu",
            "token": "[Filtered]",
            "environment": "prod",
            "release": "1.1",
            "level": "warning",
            "platform": "python",
        }
        assert int(stored.received_at.replace(tzinfo=UTC).timestamp() * 1000) == second.received_ms


async def test_retention_uses_project_or_global_period_even_when_issue_survives(resources):
    database, pipeline, settings = resources
    now = datetime.now(UTC)
    short = error_entry(1, received=now - timedelta(days=2))
    default_live = error_entry(2, received=now - timedelta(days=2))
    default_expired = error_entry(2, received=now - timedelta(days=8))
    await pipeline.persist_batch([short, default_live, default_expired])
    await PartitionManager(database, settings).cleanup()

    async with database.session() as session:
        assert set(await session.scalars(select(Issue.project_id))) == {1, 2}
        assert list(await session.scalars(select(IssueOccurrence.event_id))) == [
            UUID(default_live.event_id)
        ]
        assert list(await session.scalars(select(EventReceipt.event_id))) == [
            UUID(default_live.event_id)
        ]


async def test_cascades_and_does_not_restore_deleted_occurrence_on_redelivery(resources):
    database, pipeline, _ = resources
    first, second = error_entry(), error_entry()
    await pipeline.persist_batch([first])
    async with database.transaction() as session:
        first_issue = await session.scalar(select(Issue.id))
        await session.execute(delete(Issue).where(Issue.id == first_issue))
    other = error_entry(message="unrelated")
    await pipeline.persist_batch([other])
    await pipeline.persist_batch([first, second])
    async with database.session() as session:
        facts = {
            row.event_id: row.issue_id for row in await session.scalars(select(IssueOccurrence))
        }
        assert facts[UUID(other.event_id)] == first_issue  # SQLite reuses the deleted ID.
        assert facts[UUID(second.event_id)] != first_issue
        assert UUID(first.event_id) not in facts
        assert list(await session.scalars(select(Issue.times_seen))) == [1, 1]
        assert await session.scalar(select(func.count()).select_from(EventReceipt)) == 3
    async with database.transaction() as session:
        await ProjectRepository(session).delete(1)
    async with database.session() as session:
        assert await session.scalar(select(IssueOccurrence.event_id)) is None


async def test_pii_edit_redacts_old_facts_and_applies_to_in_flight_occurrences(
    resources, monkeypatch
):
    database, pipeline, _ = resources
    old = error_entry(tags={"private": "old"}, release="old-release", environment="old-env")
    unsampled = error_entry(tags={"private": "unsampled"}, release="old-release")
    other = error_entry(2, tags={"private": "independent"})
    await pipeline.persist_batch([old, unsampled, other])
    async with database.session() as session:
        payload = await session.scalar(
            select(Event.payload).where(Event.event_id == UUID(old.event_id))
        )
        assert payload is not None
        assert await session.get(EventReceipt, (1, UUID(unsampled.event_id))) is not None
        assert (
            await session.scalar(
                select(Event.event_id).where(Event.event_id == UUID(unsampled.event_id))
            )
            is None
        )

    prepare = pipeline._prepare

    async def prepare_across_edit(batch):
        prepared = await prepare(batch)
        async with database.transaction() as session:
            await ProjectRepository(session).update(
                1,
                settings={"scrub": {"deny_keys": ["private", "release"]}},
                name=None,
                platform=None,
                is_active=None,
                retention_days=None,
            )
        return prepared

    monkeypatch.setattr(pipeline, "_prepare", prepare_across_edit)
    new = error_entry(tags={"private": "new"}, release="sensitive-release")
    await pipeline.persist_batch([old, unsampled, new])
    await pipeline.persist_batch([new])
    async with database.session() as session:
        facts = {row.event_id: row for row in await session.scalars(select(IssueOccurrence))}
        assert set(facts) == {UUID(e.event_id) for e in (old, unsampled, other, new)}
        for entry in (old, unsampled):
            fact = facts[UUID(entry.event_id)]
            assert fact.tags == {}
            assert fact.release is fact.environment is None
            assert fact.issue_id == facts[UUID(new.event_id)].issue_id
            assert int(fact.received_at.replace(tzinfo=UTC).timestamp() * 1000) == entry.received_ms
        assert (
            await session.scalar(select(Event.payload).where(Event.event_id == UUID(old.event_id)))
            == payload
        )
        assert await session.scalar(select(Issue.times_seen).where(Issue.project_id == 1)) == 3
        assert await session.scalar(select(func.count()).select_from(EventReceipt)) == 4
        assert facts[UUID(other.event_id)].tags["private"] == "independent"
        assert facts[UUID(new.event_id)].tags == {"private": "[Filtered]", "release": "[Filtered]"}
        assert facts[UUID(new.event_id)].release == "[Filtered]"
