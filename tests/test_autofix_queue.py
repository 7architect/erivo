import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson
import pytest
import zstandard
from sqlalchemy import delete, select, update

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.autofix.evidence import load_evidence
from erivo.domains.autofix.models import AutoFixConfig, AutoFixRun
from erivo.domains.autofix.queue import AutoFixQueue
from erivo.domains.autofix.repository import AutoFixRepository, Signal
from erivo.domains.autofix.runtime import ExecutionError
from erivo.domains.events.models import Event
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.investigation.evidence import MAX_EVENT_BYTES
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'q.db'}", VALKEY_URL="")
    db = Database(settings)
    redis = create_valkey("")
    try:
        await db.create_schema()
        async with db.transaction() as session:
            session.add(Organization(id=1, name="Org", slug="org"))
            await session.flush()
            session.add_all(
                Project(id=i, organization_id=1, name=str(i), slug=str(i)) for i in (1, 2)
            )
            await session.flush()
            session.add(AutoFixConfig(project_id=1, mode="analyze", version=1, options={}))
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            db,
            ValkeyStreamBuffer(redis, "test", 20),
            storage,
            Symbolicator(db, storage, settings),
            redis,
            settings,
        )
        yield db, pipeline, AutoFixQueue(db)
    finally:
        await db.dispose()
        await redis.aclose()


def event(project=1, fingerprint="error"):
    return Entry(
        project,
        "event",
        uuid4().hex,
        int(datetime.now(UTC).timestamp() * 1000),
        "",
        orjson.dumps({"message": "failure", "fingerprint": [fingerprint]}),
    )


async def expire(db):
    async with db.transaction() as session:
        await session.execute(
            update(AutoFixRun).values(due_at=datetime.now(UTC) - timedelta(seconds=1))
        )


async def test_pipeline_signals_only_enabled_projects_and_regressions(resources):
    db, pipeline, queue = resources
    batch = [event(), event(), event(2)]
    await pipeline.persist_batch(batch)
    await pipeline.persist_batch(batch)
    await pipeline.persist_batch([event()])
    [first] = await queue.claim()
    assert first.project_id == 1 and first.trigger == "new_issue"
    assert first.event_id.hex == batch[0].event_id
    assert await queue.finish(first, "succeeded", summary="reviewed")
    async with db.transaction() as session:
        await AutoFixRepository(session).enqueue(
            [Signal(1, first.issue_id, "new_issue", first.event_id)]
        )
        await session.execute(
            update(Issue).where(Issue.id == first.issue_id).values(status="resolved")
        )
    assert not await queue.claim()
    regression = event()
    await pipeline.persist_batch([regression])
    [second] = await queue.claim()
    assert second.trigger == "regression" and second.event_id.hex == regression.event_id
    async with db.transaction() as session:
        repo = AutoFixRepository(session)
        assert [run.id for run in await repo.history(first.issue_id)] == [second.id, first.id]
        await session.execute(delete(Issue).where(Issue.id == first.issue_id))
    assert await queue.current(first.id) is None and await queue.current(second.id) is None


async def test_reclaim_lease_and_atomic_gateway_updates(resources):
    db, pipeline, queue = resources
    await pipeline.persist_batch([event()])
    a, b = await asyncio.gather(queue.claim(), queue.claim())
    [first] = a + b
    assert await queue.renew(first)
    state = {"execution_id": "e1", "snapshot": "opaque"}
    assert await queue.checkpoint(first, state)
    await expire(db)
    assert not await queue.renew(first)
    [second] = await queue.claim()
    assert second.lease_token != first.lease_token and second.attempt == first.attempt == 1
    assert second.state == state
    assert not await queue.finish(first, "succeeded")
    assert not await queue.checkpoint(first, {})
    calls = await asyncio.gather(*(queue.reserve_call(first.id, "e1", 2) for _ in range(4)))
    assert sum(calls) == 2
    assert not await queue.result(first.id, "e0", {})
    results = await asyncio.gather(
        queue.result(first.id, "e1", {"ok": True}),
        queue.result(first.id, "e1", {"ok": True}),
        queue.checkpoint(second, state),
    )
    assert sum(results[:2]) == 1 and results[2]
    assert (await queue.current(first.id)).state == {**state, "calls": 2, "result": {"ok": True}}
    assert not await queue.reserve_call(first.id, "e1", 3)
    assert await queue.checkpoint(second, {"execution_id": "e2"})
    assert not await queue.result(first.id, "e1", {})
    assert await queue.result(first.id, "e2", {})
    assert await queue.finish(second, "succeeded", pr_url="https://github.com/test/repo/pull/1")
    finished = await queue.current(first.id)
    assert finished.status == "succeeded" and finished.state == {} and finished.pr_url
    assert not await queue.result(first.id, "e2", {})


async def test_retries_are_deferred_limited_and_clear_state(resources):
    db, pipeline, queue = resources
    await pipeline.persist_batch([event()])
    for attempt in range(1, 4):
        [run] = await queue.claim()
        assert run.attempt == attempt and not run.state
        assert await queue.checkpoint(run, {"execution_id": str(attempt)})
        assert await queue.finish(run, "failed", reason="temporary", retryable=True)
        assert not await queue.claim()
        if attempt < 3:
            await expire(db)
    row = await queue.current(run.id)
    assert row.status == "failed" and row.reason == "temporary" and not row.state


@pytest.mark.parametrize("change", ["disabled", "version", "issue", "inactive"])
async def test_revoke_queued_and_running(resources, change):
    db, pipeline, queue = resources
    await pipeline.persist_batch([event(), event(fingerprint="second")])
    [first] = await queue.claim(limit=1)
    assert await queue.checkpoint(first, {"execution_id": "e1"})
    async with db.transaction() as session:
        await session.execute(
            {
                "disabled": update(AutoFixConfig).values(mode="disabled"),
                "version": update(AutoFixConfig).values(version=2),
                "issue": update(Issue).values(status="resolved"),
                "inactive": update(Project).values(is_active=False),
            }[change]
        )
    assert not await queue.result(first.id, "e1", {})
    assert not await queue.renew(first)
    assert not await queue.claim()
    async with db.session() as session:
        rows = (await session.scalars(select(AutoFixRun))).all()
        assert len(rows) == 2 and all(row.status == "cancelled" and not row.state for row in rows)


async def test_manual_coalescing_after_configuration_change(resources):
    db, pipeline, queue = resources
    entry = event()
    await pipeline.persist_batch([entry])
    [active] = await queue.claim()
    async with db.transaction() as session:
        repo = AutoFixRepository(session)
        assert (await repo.manual(active.issue_id, 1)).id == active.id
        assert await repo.manual(active.issue_id, 2) is None
        await repo.revoke(1)
        await session.execute(update(AutoFixConfig).values(version=2))

    async def start():
        async with db.transaction() as session:
            return await AutoFixRepository(session).manual(active.issue_id, 1)

    requests = await asyncio.gather(start(), start())
    [new] = await queue.claim()
    assert all(row.id == new.id for row in requests)
    assert new.config_version == 2 and new.event_id.hex == entry.event_id
    assert new.trigger == "manual" and new.id != active.id
    assert not await queue.renew(active)


async def test_queue_rollback_and_project_fairness(resources, monkeypatch):
    db, pipeline, queue = resources
    async with db.transaction() as session:
        session.add(AutoFixConfig(project_id=2, mode="analyze", version=1, options={}))
    events = [event(), event(fingerprint="another"), event(2)]
    original = AutoFixRepository.enqueue

    async def fail_after_enqueue(self, signals):
        await original(self, signals)
        raise RuntimeError("pipeline failed")

    with monkeypatch.context() as patch:
        patch.setattr(AutoFixRepository, "enqueue", fail_after_enqueue)
        with pytest.raises(RuntimeError, match="pipeline failed"):
            await pipeline.persist_batch(events)
    async with db.session() as session:
        assert await session.scalar(select(AutoFixRun.id)) is None
        assert await session.scalar(select(Issue.id)) is None
    await pipeline.persist_batch(events)
    assert {row.project_id for row in await queue.claim(2)} == {1, 2}
    [last] = await queue.claim()
    assert last.project_id == 1


async def test_evidence_pins_release_and_never_forwards_payload_or_paths(resources):
    db, pipeline, queue = resources
    frame = {
        "filename": "/home/user/app/server.py?token=private",
        "in_app": True,
        "lineno": 12,
        "function": "secret",
        "vars": {"password": "private"},
    }
    exc = {"type": "ns.ValueError", "value": "private", "stacktrace": {"frames": [frame]}}
    payload = orjson.dumps({"release": "v1", "exception": {"values": [exc]}})
    await pipeline.persist_batch([replace(event(), payload=payload)])
    [run] = await queue.claim()
    evidence = await load_evidence(db, run)
    assert evidence.project.id == 1 and evidence.release == "v1"
    assert evidence.paths == ["home/user/app/server.py"]
    assert evidence.context == {
        "exception_type": "ns.ValueError",
        "frames": [{"filename": "server.py", "line": 12}],
    }
    async with db.transaction() as session:
        await session.execute(update(Release).values(ref="a" * 40))
        await session.execute(
            update(Project)
            .where(Project.id == 1)
            .values(settings={"scrub": {"deny_keys": ["type"]}})
        )
    clean = await load_evidence(db, run)
    assert clean.release == "a" * 40 and clean.context == {"frames": evidence.context["frames"]}
    for name, value in (
        ("event_id", None),
        ("event_id", uuid4()),
        ("issue_id", 2),
        ("project_id", 2),
    ):
        old = getattr(run, name)
        setattr(run, name, value)
        with pytest.raises(ExecutionError, match="missing_event"):
            await load_evidence(db, run)
        setattr(run, name, old)


async def test_evidence_rejects_absent_and_malformed_evidence(resources):
    db, pipeline, queue = resources
    await pipeline.persist_batch([event()])
    [run] = await queue.claim()
    with pytest.raises(ExecutionError, match="missing_release"):
        await load_evidence(db, run)
    huge = zstandard.ZstdCompressor(write_content_size=False).compress(
        b"a" * (MAX_EVENT_BYTES + 100)
    )
    for payload, reason in (
        (huge, "event_too_large"),
        (b"bad", "invalid_event"),
        (zstandard.compress(b"{}"), "missing_frames"),
    ):
        async with db.transaction() as session:
            await session.execute(update(Event).values(payload=payload, release="v1"))
        with pytest.raises(ExecutionError, match=reason):
            await load_evidence(db, run)


@pytest.fixture
def postgres(monkeypatch):
    from alembic import command
    from alembic.config import Config
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        monkeypatch.setenv("DATABASE_URL", url)
        config = Config("alembic.ini")
        command.upgrade(config, "head")
        command.check(config)
        yield url
        command.downgrade(config, "e1d93ba054ca")


@pytest.mark.integration
async def test_postgres_migration_and_competing_workers(postgres):
    db = Database(Settings(DATABASE_URL=postgres))
    try:
        async with db.transaction() as session:
            session.add(Organization(id=1, name="Org", slug="org"))
            await session.flush()
            session.add(Project(id=1, organization_id=1, name="App", slug="app"))
            await session.flush()
            session.add(AutoFixConfig(project_id=1, mode="analyze", version=1, options={}))
            now = datetime.now(UTC)
            session.add_all(
                Issue(
                    id=i,
                    short_id=i,
                    project_id=1,
                    title="problem",
                    culprit="fn",
                    level="error",
                    platform="python",
                    type="error",
                    meta={},
                    first_seen=now,
                    last_seen=now,
                )
                for i in range(1, 7)
            )
            await session.flush()
            signals = [Signal(1, i, "new_issue", uuid4()) for i in range(1, 7)]
            await AutoFixRepository(session).enqueue(signals * 2)
        queue = AutoFixQueue(db)
        a, b = await asyncio.gather(queue.claim(3), queue.claim(3))
        assert len(a) == len(b) == 3 and len({row.id for row in a + b}) == 6
        row = a[0]
        assert await queue.checkpoint(row, {"execution_id": "test"})
        assert (
            sum(await asyncio.gather(*(queue.reserve_call(row.id, "test", 1) for _ in range(3))))
            == 1
        )
        async with db.transaction() as session:
            await AutoFixRepository(session).revoke(1)
        assert not await queue.finish(row, "succeeded")
        assert not await queue.claim()
    finally:
        await db.dispose()


async def test_cancelled_rows_do_not_consume_claim_limit(resources):
    db, pipeline, queue = resources
    await pipeline.persist_batch([event(fingerprint=str(i)) for i in range(3)])
    async with db.transaction() as session:
        ids = list(await session.scalars(select(AutoFixRun.issue_id).order_by(AutoFixRun.id)))
        await session.execute(update(Issue).where(Issue.id.in_(ids[:2])).values(status="resolved"))
    [ready] = await queue.claim(2)
    assert ready.issue_id == ids[2]
    async with db.session() as session:
        assert list(await session.scalars(select(AutoFixRun.status).order_by(AutoFixRun.id))) == [
            "cancelled",
            "cancelled",
            "running",
        ]
