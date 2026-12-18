from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.normalize import normalize
from erivo.domains.pipeline.sampling import select_examples
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def event(second: int, release: str = "v1", environment: str = "prod") -> Entry:
    return Entry(
        1,
        "event",
        uuid4().hex,
        int((BASE + timedelta(seconds=second)).timestamp() * 1000),
        "",
        orjson.dumps({"message": "failure", "release": release, "environment": environment}),
    )


def test_first_and_last_use_batch_order():
    events = [normalize(event(i)) for i in (3, 0, 5, 1)]
    assert select_examples(events, 2) == [events[0], events[-1]]


def test_new_release_environment_pairs_win_over_time():
    events = [
        normalize(entry)
        for entry in (
            event(0),
            event(1, "v2"),
            event(2, "v2"),
            event(3, environment="stage"),
            event(50),
            event(100),
        )
    ]
    assert select_examples(events, 4) == [events[i] for i in (0, 1, 3, 5)]
    assert select_examples(events, 5) == [events[i] for i in (0, 1, 3, 4, 5)]


def test_fill_largest_time_gaps_without_reordering_output():
    events = [replace(normalize(event(i)), received=BASE) for i in (0, 51, 75, 1, 25, 50, 100)]
    assert select_examples(events, 5) == [events[i] for i in (0, 2, 4, 5, 6)]


def test_time_coverage_can_extend_past_batch_endpoints():
    events = [normalize(event(i)) for i in (25, 20, 0, 25, 100, 50)]
    assert select_examples(events, 4) == [events[i] for i in (0, 2, 4, 5)]
    tied = [replace(item, timestamp=BASE) for item in events]
    selection = select_examples(tied, 4)
    assert len({item.event_id for item in selection}) == 4
    assert selection == [item for item in tied if item in selection]


async def test_sampling_preserves_hourly_cap_old_payloads_receipts_and_attachment(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'sampling.db'}",
        VALKEY_URL="",
        STORE_PER_ISSUE_HOURLY=1,
    )
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Org", slug="org"))
            await session.flush()
            session.add(
                Project(
                    id=1,
                    organization_id=1,
                    name="App",
                    slug="app",
                    settings={"store_per_issue_hourly": 3},
                )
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
        old = event(0)
        await pipeline.persist_batch([old])
        first, skipped, last = (event(i) for i in (1, 2, 3))
        attachment = replace(last, type="attachment", filename="log.txt", payload=b"content")
        next_hour = [event(i) for i in (3600, 3601, 3602, 3603, 3604)]
        batch = [next_hour[0], first, skipped, last, attachment, *next_hour[1:]]
        await pipeline.persist_batch(batch)
        await pipeline.persist_batch(batch)
        overflow = event(4)
        await pipeline.persist_batch([overflow])

        async with database.session() as session:
            stored = {value.hex for value in await session.scalars(select(Event.event_id))}
            assert stored == {
                item.event_id
                for item in (old, first, last, next_hour[0], next_hour[2], next_hour[4])
            }
            receipts = {value.hex for value in await session.scalars(select(EventReceipt.event_id))}
            assert receipts == {
                item.event_id for item in (old, first, skipped, last, *next_hour, overflow)
            }
            assert (await session.scalars(select(Issue.times_seen))).one() == len(receipts)
            saved = (await session.scalars(select(Attachment))).one()
            assert saved.event_id.hex == last.event_id
            assert saved.name == "log.txt"
            assert await storage.get(saved.storage_key) == b"content"
    finally:
        await database.dispose()
        await redis.aclose()
