from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from test_occurrences import error_entry
from testcontainers.community.postgres import PostgresContainer

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.models import Event, EventReceipt
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import ValkeyStreamBuffer
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueStatBucket
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project


@pytest.fixture(params=["lite", pytest.param("pro", marks=pytest.mark.integration)])
def database_url(request, monkeypatch):
    if request.param == "lite":
        yield "sqlite+aiosqlite:///:memory:"
        return
    with PostgresContainer("postgres:17-alpine", driver="asyncpg") as postgres:
        url = postgres.get_connection_url()
        with monkeypatch.context() as env:
            env.setenv("DATABASE_URL", url)
            command.upgrade(Config("alembic.ini"), "head")
        yield url


@pytest.fixture
async def replay_pipeline(database_url, tmp_path):
    settings = Settings(
        DATABASE_URL=database_url,
        VALKEY_URL="",
        EVENT_RETENTION_DAYS=7,
        STORE_PER_ISSUE_HOURLY=0,
    )
    database = Database(settings)
    redis = create_valkey("")
    partitions = PartitionManager(database, settings)
    try:
        if database_url.startswith("sqlite"):
            await database.create_schema()
        await partitions.maintain()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add(Project(id=1, organization_id=1, name="App", slug="app", retention_days=1))
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            database,
            ValkeyStreamBuffer(redis, "test", 10),
            storage,
            Symbolicator(database, storage, settings),
            redis,
            settings,
        )
        yield database, pipeline, partitions
    finally:
        await database.dispose()
        await redis.aclose()


async def test_first_delivery_survives_retention_and_does_not_count_twice(replay_pipeline):
    database, pipeline, partitions = replay_pipeline
    now = datetime.now(UTC)
    seed = error_entry(received=now, message="duplicate")
    fresh = error_entry(received=now, message="duplicate")
    # Dead-letter replay preserves the old received_ms, even if delivered after fresh.
    older = replace(fresh, received_ms=fresh.received_ms - 25 * 60 * 60 * 1000)
    expired = error_entry(received=now - timedelta(hours=25), message="duplicate")

    await pipeline.persist_batch([seed])
    await pipeline.persist_batch([fresh, older, expired])
    await partitions.cleanup()
    await pipeline.persist_batch([fresh])

    fresh_id = UUID(fresh.event_id)
    live_ids = {UUID(seed.event_id), fresh_id}
    received = datetime.fromtimestamp(fresh.received_ms / 1000, UTC)
    async with database.session() as session:
        for model in (EventReceipt, IssueOccurrence):
            rows = dict((await session.execute(select(model.event_id, model.received_at))).all())
            assert rows.keys() == live_ids
            assert rows[fresh_id].replace(tzinfo=UTC) == received
        assert list(await session.scalars(select(Event.event_id))) == [UUID(seed.event_id)]
        assert await session.scalar(select(Issue.times_seen)) == 3
        assert await session.scalar(select(func.sum(IssueStatBucket.count))) == 2
