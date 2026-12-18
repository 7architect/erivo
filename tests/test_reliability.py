import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, func, insert, select

from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.models import AlertDelivery, AlertRule, NotificationOutbox
from erivo.domains.alerts.service import AlertService
from erivo.domains.events.garbage import collect
from erivo.domains.events.models import Attachment, Event
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.events.service import EventService
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.ingest.buffer import BufferFullError, Entry, ValkeyStreamBuffer
from erivo.domains.ingest.recovery import dead_letters, replay
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    Transaction,
    UptimeMonitor,
)
from erivo.domains.telemetry.statistics import StatisticsRepository
from erivo.domains.telemetry.uptime import UptimeService


@pytest.fixture(scope="module", params=["lite", pytest.param("pro", marks=pytest.mark.integration)])
def urls(request):
    if request.param == "lite":
        yield "sqlite+aiosqlite:///:memory:", ""
        return
    from testcontainers.postgres import PostgresContainer
    from testcontainers.redis import RedisContainer

    with (
        PostgresContainer("postgres:17-alpine", driver="asyncpg") as pg,
        RedisContainer("valkey/valkey:8-alpine") as valkey,
    ):
        import asyncio

        from sqlalchemy import text

        async def create_extensions():
            database = Database(Settings(DATABASE_URL=pg.get_connection_url()))
            async with database.transaction() as session:
                await session.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await database.dispose()

        asyncio.run(create_extensions())
        yield (
            pg.get_connection_url(),
            f"redis://{valkey.get_container_host_ip()}:{valkey.get_exposed_port(6379)}/0",
        )


@pytest.fixture
async def resources(tmp_path, urls):
    db_url, valkey_url = urls
    settings = Settings(
        DATABASE_URL=db_url,
        VALKEY_URL=valkey_url,
        FILE_STORAGE_PATH=str(tmp_path),
        ALLOW_PRIVATE_WEBHOOKS=True,
    )
    database = Database(settings)
    await database.create_schema()
    redis = create_valkey(valkey_url)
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
        yield database, redis, settings
    finally:
        async with database.transaction() as session:
            await session.execute(delete(Organization).where(Organization.id == 1))
        await database.dispose()
        await redis.aclose()


async def test_scheduler_reaches_due_monitors_after_first_page(resources):
    database, _, settings = resources
    now = datetime.now(UTC)
    async with database.transaction() as session:
        session.add_all(
            [
                UptimeMonitor(
                    project_id=1,
                    slug=str(i),
                    name=str(i),
                    url=f"https://example.org/{i}",
                    is_active=i != 51,
                    last_checked_at=now if i < 50 else None,
                )
                for i in range(53)
            ]
        )
    requests = []

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        service = UptimeService(database, http, settings)
        await service.check_due()
        await service.check_due()
    assert sorted(requests) == ["/50", "/52"]
    async with database.session() as session:
        assert sorted(await session.scalars(select(CheckIn.monitor_slug))) == ["50", "52"]


async def test_full_windows_and_independent_rule_thresholds(resources):
    database, redis, settings = resources
    now = datetime.now(UTC)
    since = now - timedelta(hours=1)
    async with database.transaction() as session:
        for i in range(0, 20001, 1000):
            durations = range(i, min(i + 1000, 20001))
            await session.execute(
                insert(Transaction),
                [
                    dict(
                        id=uuid4(),
                        project_id=1,
                        name="POST",
                        started_at=now,
                        payload={},
                        duration_ms=duration,
                        status="error" if duration == 20000 else "ok",
                    )
                    for duration in durations
                ],
            )
            await session.execute(
                insert(MetricPoint),
                [
                    dict(
                        project_id=1,
                        timestamp=now,
                        name="latency",
                        metric_type="distribution",
                        value=duration,
                    )
                    for duration in durations
                ],
            )
        session.add(Transaction(id=uuid4(), project_id=2, name="Other", started_at=now, payload={}))
        for threshold in (20001, 20002):
            session.add(
                AlertRule(
                    name=str(threshold),
                    project_id=1,
                    kind="metric",
                    threshold=threshold,
                    filters={"metric": "transactions"},
                    actions=[{"type": "email", "to": "oncall@example.org"}],
                )
            )
    async with database.session() as session:
        stats = StatisticsRepository(session)
        summary = await stats.transactions(since, project_id=1)
        assert summary == dict(
            count=20001,
            p50_ms=10000,
            p95_ms=19000,
            p99_ms=19800,
            error_rate=pytest.approx(1 / 20001),
        )
        grouped = await stats.transactions(
            since, project_id=None, organization_id=1, group_names=True
        )
        assert grouped["by_name"][0] == summary | {"name": "POST"}
        assert grouped["by_name"][1]["p95_ms"] is None
        points = await stats.metrics(1, since)
        assert (points[0].count, points[0].sum, points[0].p95) == (20001, 200010000, 19000)

    async with httpx.AsyncClient() as client:
        alerts = AlertService(database, redis, settings, client, SecretBox(settings.SECRET_KEY))
        await alerts.check_metrics()
        await alerts.check_metrics()
    async with database.session() as session:
        query = select(AlertRule.name).join(AlertDelivery)
        assert list(await session.scalars(query)) == ["20001"]


async def test_retention_and_orphan_cleanup(resources, tmp_path):
    database, _, settings = resources
    old = datetime.now(UTC) - timedelta(days=2)
    old_ms = int(old.timestamp() * 1000)
    storage = LocalStorage(str(tmp_path))
    event_id = uuid4()
    async with database.transaction() as session:
        for project_id in (1, 2):
            key = f"attachments/{project_id}/{event_id.hex}/" + "a" * 64
            await storage.put(key, b"file")
            os.utime(tmp_path / key, (old.timestamp(), old.timestamp()))
            session.add(
                Attachment(
                    project_id=project_id,
                    event_id=event_id,
                    stream_id=f"{old_ms}-0",
                    name="data",
                    storage_key=key,
                    size=4,
                )
            )
            session.add(
                Transaction(
                    id=uuid4(),
                    project_id=project_id,
                    name="GET",
                    started_at=old,
                    received_at=old,
                    payload={},
                )
            )
    actor = AuthenticatedUser(1, "admin@example.org", True, 1, ["*"])
    service = EventService(database)
    attachments = await service.attachments(actor, "example", "one", event_id)
    assert len(attachments) == 1 and attachments[0].project_id == 1
    await PartitionManager(database, settings).cleanup()
    async with database.session() as session:
        assert list(await session.scalars(select(Transaction.project_id))) == [2]
        assert list(await session.scalars(select(Attachment.project_id))) == [2]
    with pytest.raises(FileNotFoundError):
        await storage.get(attachments[0].storage_key)
    orphan = f"attachments/1/{event_id.hex}/" + "b" * 64
    await storage.put(orphan, b"unused")
    os.utime(tmp_path / orphan, (old.timestamp(), old.timestamp()))
    assert await collect(database, settings) == 1
    assert await storage.get(orphan) == b"unused"
    assert await collect(database, settings, apply=True) == 1
    assert await collect(database, settings) == 0
    assert await storage.get(key) == b"file"


async def test_dead_letter_replay_after_commit_is_idempotent(resources, tmp_path):
    database, redis, settings = resources
    storage = LocalStorage(str(tmp_path))
    buffer = ValkeyStreamBuffer(redis, "test", 20)
    await buffer.initialize()
    pipeline = IngestPipelineService(
        database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
    )
    now = int(datetime.now(UTC).timestamp() * 1000)
    event_id = uuid4().hex
    entries = [
        Entry(1, "log", event_id, now, "", b'{"body":"example"}'),
        Entry(
            1,
            "trace_metric",
            event_id,
            now,
            "",
            b'{"items":[{"name":"x","type":"counter","value":2}]}',
        ),
    ]
    assert await buffer.put(entries)
    delivered = await buffer.take(2, 100)
    assert len(delivered) == 2
    await pipeline.persist_batch(delivered)
    for entry in delivered:
        await buffer.dead(entry, "TestFailure")
        await buffer.dead(entry, "TestFailure")
    dead = await dead_letters(redis, 10)
    assert len(dead) == 2
    assert not any("example" in repr(item) for item in dead)
    with pytest.raises(BufferFullError):
        await replay(redis, dead[0]["id"], 0)
    for item in dead:
        assert await replay(redis, item["id"], 20)
        assert await replay(redis, item["id"], 20) is None
    repeated = await buffer.take(2, 100)
    assert [entry.delivery_id for entry in repeated] == [entry.stream_id for entry in delivered]
    await pipeline.process(repeated)
    async with database.session() as session:
        for table in (MetricPoint, LogRecord):
            assert await session.scalar(select(func.count()).select_from(table)) == 1
    assert await buffer.stats() == {"length": 0, "pending": 0, "dead": 0, "lag_ms": 0}


async def test_replayed_events_do_not_reopen_or_count_twice(resources, tmp_path):
    database, redis, settings = resources
    await PartitionManager(database, settings).maintain()
    storage = LocalStorage(str(tmp_path))
    buffer = ValkeyStreamBuffer(redis, "test", 20)
    pipeline = IngestPipelineService(
        database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
    )
    async with database.transaction() as session:
        project = await session.get(Project, 1)
        project.settings = {"store_per_issue_hourly": 0}

    now = int(datetime.now(UTC).timestamp() * 1000)
    payload = b'{"message":"failure","environment":"prod"}'
    first = Entry(1, "event", uuid4().hex, now, "", payload)
    second = Entry(1, "event", uuid4().hex, now, "", payload)
    await pipeline.persist_batch([first, first])
    async with database.transaction() as session:
        issue = await session.scalar(select(Issue))
        assert issue.times_seen == 1
        issue.status = "resolved"

    await pipeline.persist_batch([first])
    async with database.session() as session:
        assert await session.scalar(select(Issue.status)) == "resolved"

    await pipeline.persist_batch([second])
    await pipeline.persist_batch([second])
    async with database.session() as session:
        issue = await session.scalar(select(Issue))
        assert issue.status == "unresolved"
        assert issue.times_seen == 2
        stored = (await session.scalars(select(Event))).one()
        assert stored.event_id.hex == first.event_id
        assert stored.environment == "prod"
        kinds = await session.scalars(
            select(NotificationOutbox.kind).order_by(NotificationOutbox.id)
        )
        assert list(kinds) == ["new_issue", "regression"]
