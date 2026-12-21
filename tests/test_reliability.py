import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import orjson
import pytest
from redis.exceptions import RedisError
from sqlalchemy import delete, event, func, insert, select, text
from starlette.applications import Starlette
from starlette.routing import Route

from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.models import AlertDelivery, AlertRule, NotificationOutbox
from erivo.domains.alerts.service import AlertService
from erivo.domains.events.garbage import collect
from erivo.domains.events.models import Attachment, Event, EventReceipt
from erivo.domains.events.partitions import PartitionManager, partition_name
from erivo.domains.events.service import EventService
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache
from erivo.domains.ingest.buffer import (
    DEAD,
    GROUP,
    STREAM,
    BufferFullError,
    Entry,
    ValkeyStreamBuffer,
)
from erivo.domains.ingest.controller import IngestController
from erivo.domains.ingest.limits import RateLimiter
from erivo.domains.ingest.outcomes import OutcomeSink
from erivo.domains.ingest.recovery import dead_letters, replay
from erivo.domains.ingest.service import IngestService
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueStatBucket, IssueTagValue
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.repository import PipelineRepository
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import (
    CheckIn,
    LogRecord,
    MetricPoint,
    ProfileRecord,
    ReplaySegment,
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
    from testcontainers.community.postgres import PostgresContainer
    from testcontainers.community.redis import RedisContainer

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


async def test_recording_retention_caps_follow_project_and_received_at(resources, caplog):
    database, _, settings = resources
    now = datetime.now(UTC)
    async with database.transaction() as session:
        for project_id in (1, 2):
            for age in (2, 4, 6):
                attributes = {
                    "project_id": project_id,
                    "timestamp": now - timedelta(days=100),
                    "received_at": now - timedelta(days=age),
                    "payload": {},
                }
                session.add(ProfileRecord(id=uuid4(), **attributes))
                session.add(
                    ReplaySegment(
                        replay_id=uuid4(), segment_id=age, kind="replay_event", **attributes
                    )
                )
    await PartitionManager(database, settings).cleanup()
    async with database.session() as session:
        for model in (ProfileRecord, ReplaySegment):
            assert list(await session.scalars(select(model.project_id))) == [2, 2, 2]

    settings.REPLAY_RETENTION_DAYS = 3
    settings.PROFILE_RETENTION_DAYS = 5
    manager = PartitionManager(database, settings)
    with caplog.at_level("INFO", logger="erivo.domains.events.partitions"):
        await manager.cleanup()
        await manager.cleanup()
    async with database.session() as session:
        assert list(await session.scalars(select(ReplaySegment.segment_id))) == [2]
        assert await session.scalar(select(func.count()).select_from(ProfileRecord)) == 2
    assert "replay_segments" in caplog.text and "profiles" in caplog.text


async def test_partition_drop_respects_longest_project_period(resources):
    database, _, settings = resources
    if settings.lite:
        await PartitionManager(database, settings).maintain()
        return
    settings.EVENT_RETENTION_DAYS = 2
    today = datetime.now(UTC).date()
    keep, remove = (today - timedelta(days=age) for age in (4, 7))
    async with database.transaction() as session:
        project = await session.get(Project, 2)
        project.retention_days = 5
        for day in (keep, remove):
            await session.execute(
                text(
                    f"CREATE TABLE {partition_name(day)} PARTITION OF events "
                    f"FOR VALUES FROM ('{day} 00:00:00+00') "
                    f"TO ('{day + timedelta(days=1)} 00:00:00+00')"
                )
            )
    manager = PartitionManager(database, settings)
    await manager.maintain()
    await manager.maintain()
    async with database.session() as session:
        query = text("SELECT to_regclass(:name)")
        assert await session.scalar(query, {"name": partition_name(keep)}) is not None
        assert await session.scalar(query, {"name": partition_name(remove)}) is None


async def test_s3_gc_after_interrupted_cleanup_keeps_referenced_and_recent(resources, monkeypatch):
    database, _, settings = resources
    settings.FILE_STORAGE = "s3"
    now = datetime.now(UTC)
    old = now - timedelta(days=2)
    event_id = uuid4()
    stream_id = f"{int(old.timestamp() * 1000)}-0"
    key = f"attachments/1/{event_id.hex}/{stream_id}/" + "a" * 64
    live = f"attachments/2/{event_id.hex}/{stream_id}/" + "b" * 64
    async with database.transaction() as session:
        for project_id, storage_key in [(1, key), (2, live)]:
            session.add(
                Attachment(
                    project_id=project_id,
                    event_id=event_id,
                    stream_id=stream_id,
                    name="example",
                    storage_key=storage_key,
                    size=1,
                )
            )
    client = Mock()
    monkeypatch.setattr("boto3.client", Mock(return_value=client))
    client.delete_object.side_effect = OSError("remote storage unavailable")
    with pytest.raises(OSError):
        await PartitionManager(database, settings).cleanup()
    client.delete_object.assert_called_once_with(Bucket=settings.S3_BUCKET, Key=key)
    client.delete_object.reset_mock(side_effect=True)
    client.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": key, "LastModified": old}, {"Key": live, "LastModified": old}]},
        {"Contents": [{"Key": key[:-1] + "c", "LastModified": now}]},
    ]
    assert await collect(database, settings) == 1
    client.delete_object.assert_not_called()
    assert await collect(database, settings, apply=True) == 1
    client.delete_object.assert_called_once_with(Bucket=settings.S3_BUCKET, Key=key)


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


async def test_ingest_retry_after_full_or_unavailable_stream(resources, monkeypatch):
    _, redis, settings = resources
    buffer = ValkeyStreamBuffer(redis, "worker", 2)
    await buffer.initialize()
    keys = ProjectKeyCache(AsyncMock(return_value=ProjectKey(1, True)))
    service = IngestService(keys, RateLimiter(redis), buffer, Mock(spec=OutcomeSink))
    controller = IngestController(settings, service)
    app = Starlette(
        routes=[Route("/api/{project_id:int}/{kind}/", controller.__call__, methods=["POST"])]
    )
    event_id = uuid4().hex
    url = "/api/1/envelope/?sentry_key=test"
    content = (
        b'{"event_id":"' + event_id.encode() + b'"}\n'
        b'{"type":"event"}\n{}\n{"type":"attachment","filename":"log"}\ndata'
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://erivo.test"
    ) as client:
        with monkeypatch.context() as patch:
            patch.setattr(redis, "eval", AsyncMock(side_effect=RedisError("offline")))
            unavailable = await client.post(url, content=content)
            assert unavailable.status_code == 503 and int(unavailable.headers["Retry-After"]) > 0
        assert await buffer.put([Entry(1, "log", uuid4().hex, 0, "", b"{}")])
        full = await client.post(url, content=content)
        assert full.status_code == 503 and int(full.headers["Retry-After"]) > 0
        assert (await buffer.stats())["length"] == 1
        await buffer.ack(await buffer.take(1, 100))
        for _ in range(2):
            response = await client.post(url, content=content)
            assert response.status_code == 200 and response.json()["id"] == event_id
    entries = await buffer.take(2, 100)
    assert [entry.type for entry in entries] == ["event", "attachment"]
    await buffer.ack(entries)


async def test_same_attachment_bytes_with_different_names_survive_dedup(resources):
    _, redis, _ = resources
    buffer = ValkeyStreamBuffer(redis, "worker", 2)
    await buffer.initialize()
    event_id = uuid4().hex
    for filename in ("first.log", "second.log"):
        attachment = Entry(1, "attachment", event_id, 0, "", b"same", filename)
        assert await buffer.put([attachment])
        assert not await buffer.put([attachment])
    entries = await buffer.take(2, 100)
    assert [entry.filename for entry in entries] == ["first.log", "second.log"]
    await buffer.ack(entries)


async def test_local_storage_cleans_partial_write_and_keeps_old_contents(tmp_path, monkeypatch):
    storage = LocalStorage(str(tmp_path))
    await storage.put("file", b"before")

    def partial_write(path, data):
        with path.open("wb") as file:
            file.write(data[:1])
            raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", partial_write)
        with pytest.raises(OSError, match="disk full"):
            await storage.put("file", b"new")
    assert list(tmp_path.iterdir()) == [tmp_path / "file"]
    assert await storage.get("file") == b"before"


async def test_rollback_then_lost_ack_reclaims_once(resources, tmp_path, monkeypatch):
    database, redis, settings = resources
    await PartitionManager(database, settings).maintain()
    storage = LocalStorage(str(tmp_path))
    buffer = ValkeyStreamBuffer(redis, "old", 20)
    await buffer.initialize()
    pipeline = IngestPipelineService(
        database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
    )
    now = int(datetime.now(UTC).timestamp() * 1000)
    entry = Entry(1, "event", uuid4().hex, now, "", b'{"message":"failure","user":{"id":"a"}}')
    assert await buffer.put([entry])
    [delivered] = await buffer.take(1, 100)
    with monkeypatch.context() as patch:
        patch.setattr(PipelineRepository, "copy_events", AsyncMock(side_effect=OSError("DB down")))
        with pytest.raises(OSError, match="DB down"):
            await pipeline.persist_batch([delivered])
    async with database.session() as session:
        for model in (
            Issue,
            IssueOccurrence,
            EventReceipt,
            Event,
            IssueStatBucket,
            NotificationOutbox,
        ):
            assert await session.scalar(select(func.count()).select_from(model)) == 0
    assert (await buffer.stats())["pending"] == 1

    with monkeypatch.context() as patch:
        patch.setattr(buffer, "ack", AsyncMock(side_effect=RedisError("lost ack")))
        with pytest.raises(RedisError, match="lost ack"):
            await pipeline.process([delivered])
    assert (await buffer.stats())["pending"] == 1
    async with database.session() as session:
        issue_id = await session.scalar(select(Issue.id))
        assert issue_id is not None
    assert await redis.pfcount(f"users:{issue_id}") == 1
    assert 0 < await redis.ttl(f"users:{issue_id}") <= settings.ISSUE_RETENTION_DAYS * 86400

    # Age the pending record without sleeping for the production reclaim interval.
    await redis.xclaim(STREAM, GROUP, "old", 0, [delivered.stream_id], idle=61000, justid=True)
    replacement = ValkeyStreamBuffer(redis, "replacement", 20)
    claimed = await replacement.reclaim(10, settings.PIPELINE_MAX_DELIVERIES)
    assert claimed == [delivered]
    await IngestPipelineService(
        database, replacement, storage, Symbolicator(database, storage, settings), redis, settings
    ).process(claimed)
    async with database.session() as session:
        assert await session.scalar(select(Issue.times_seen)) == 1
        for model in (IssueOccurrence, EventReceipt, Event, IssueStatBucket, NotificationOutbox):
            assert await session.scalar(select(func.count()).select_from(model)) == 1
    assert await buffer.stats() == {"length": 0, "pending": 0, "dead": 0, "lag_ms": 0}


async def test_attachment_failure_survives_dead_letter_outage(resources, tmp_path, monkeypatch):
    database, redis, settings = resources
    storage = LocalStorage(str(tmp_path))
    buffer = ValkeyStreamBuffer(redis, "worker", 20)
    await buffer.initialize()
    pipeline = IngestPipelineService(
        database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
    )
    event_id = uuid4().hex
    now = int(datetime.now(UTC).timestamp() * 1000)
    assert await buffer.put(
        [
            Entry(1, "log", event_id, now, "", b'{"body":"ok"}'),
            Entry(1, "attachment", event_id, now, "", b"file", "data"),
        ]
    )
    batch = await buffer.take(2, 100)
    with monkeypatch.context() as patch:
        patch.setattr(storage, "put", AsyncMock(side_effect=OSError("unavailable")))
        # Fail the Lua XADD to the dead-letter stream before XACK.
        await redis.set(DEAD, "wrong type")
        try:
            with pytest.raises(RedisError):
                await pipeline.process(batch)
        finally:
            await redis.delete(DEAD)
        assert (await buffer.stats())["pending"] == 1
        await pipeline.process(batch[1:])
    [failed] = await dead_letters(redis, 1)
    assert failed["eid"] == event_id and failed["t"] == "attachment"
    assert await replay(redis, failed["id"], 20)
    await pipeline.process(await buffer.take(1, 100))
    async with database.session() as session:
        assert await session.scalar(select(func.count()).select_from(LogRecord)) == 1
        [attachment] = await session.scalars(select(Attachment))
        assert attachment.stream_id == batch[1].stream_id
        assert await storage.get(attachment.storage_key) == b"file"
    assert await buffer.stats() == {"length": 0, "pending": 0, "dead": 0, "lag_ms": 0}


async def test_batched_issue_updates_and_sampling_across_hours(resources, tmp_path):
    database, redis, settings = resources
    settings.STORE_PER_ISSUE_HOURLY = 1
    await PartitionManager(database, settings).maintain()
    storage = LocalStorage(str(tmp_path))
    pipeline = IngestPipelineService(
        database,
        ValkeyStreamBuffer(redis, "worker", 20),
        storage,
        Symbolicator(database, storage, settings),
        redis,
        settings,
    )
    hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    def entry(group, offset, level, release):
        when = hour + timedelta(seconds=offset)
        payload = orjson.dumps(
            {
                "message": "test",
                "fingerprint": [group],
                "timestamp": when.isoformat(),
                "level": level,
                "release": release,
            }
        )
        return Entry(1, "event", uuid4().hex, int(when.timestamp() * 1000), "", payload)

    groups = ["one", "two", "three"]
    await pipeline.persist_batch([entry(group, -1, "warning", "prior") for group in groups])
    entries = [
        item
        for group in groups
        for item in (
            entry(group, 1, "error", None),
            entry(group, -30, "fatal", "older"),
            entry(group, 0, "warning", "intermediate"),
        )
    ]
    statements = []

    def trace(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.lower().split()))

    event.listen(database.engine.sync_engine, "before_cursor_execute", trace)
    try:
        await pipeline.persist_batch(entries)
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", trace)
    assert sum(sql.startswith("update issues ") for sql in statements) == 1
    assert sum(sql.startswith("insert into issue_stat_buckets ") for sql in statements) == 1
    assert sum(" from events " in sql for sql in statements) == 2
    await pipeline.persist_batch(entries)
    async with database.session() as session:
        issues = (await session.scalars(select(Issue))).all()
        assert len(issues) == 3
        for issue in issues:
            assert (issue.times_seen, issue.level, issue.last_release) == (4, "error", "prior")
            assert issue.first_seen.replace(tzinfo=UTC) == hour - timedelta(seconds=30)
            assert issue.last_seen.replace(tzinfo=UTC) == hour + timedelta(seconds=1)
            buckets = select(IssueStatBucket.count).where(IssueStatBucket.issue_id == issue.id)
            assert list(await session.scalars(buckets.order_by(IssueStatBucket.bucket))) == [2, 2]
            assert await session.scalar(select(func.count()).where(Event.issue_id == issue.id)) == 2


async def test_batch_tags_preserve_per_issue_cap_and_counts(resources, tmp_path):
    database, redis, settings = resources
    settings.TAG_VALUES_PER_KEY_CAP = 2
    await PartitionManager(database, settings).maintain()
    storage = LocalStorage(str(tmp_path))
    pipeline = IngestPipelineService(
        database,
        ValkeyStreamBuffer(redis, "worker", 20),
        storage,
        Symbolicator(database, storage, settings),
        redis,
        settings,
    )
    now = datetime.now(UTC).replace(microsecond=0)

    def tagged(project_id, stage, offset):
        payload = orjson.dumps(
            {
                "message": "test",
                "tags": {"stage": stage, "region": "one"},
                "timestamp": (now + timedelta(seconds=offset)).isoformat(),
            }
        )
        return Entry(project_id, "event", uuid4().hex, int(now.timestamp() * 1000), "", payload)

    await pipeline.persist_batch([tagged(1, "z", 0), tagged(2, "b", 0)])
    entries = [
        tagged(pid, stage, i) for pid in (1, 2) for i, stage in enumerate(("b", "a", "z", "z"), 1)
    ]
    statements = []

    def trace(conn, cursor, statement, parameters, context, executemany):
        if "issue_tag_values" in statement:
            statements.append(statement.split()[0])

    event.listen(database.engine.sync_engine, "before_cursor_execute", trace)
    try:
        await pipeline.persist_batch(entries)
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", trace)
    assert statements == ["SELECT", "INSERT"]
    await pipeline.persist_batch(entries)
    async with database.session() as session:
        rows = await session.execute(select(Issue.project_id, IssueTagValue).join(IssueTagValue))
        tags = {(pid, tag.key, tag.value): tag for pid, tag in rows}
        assert {key: tag.count for key, tag in tags.items()} == {
            (1, "stage", "a"): 1,
            (1, "stage", "z"): 3,
            (2, "stage", "a"): 1,
            (2, "stage", "b"): 2,
            (1, "region", "one"): 5,
            (2, "region", "one"): 5,
        }
        original = tags[1, "stage", "z"]
        assert original.first_seen.replace(tzinfo=UTC) == now
        assert original.last_seen.replace(tzinfo=UTC) == now + timedelta(seconds=4)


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
