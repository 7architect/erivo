from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
import orjson
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport
from sqlalchemy import event, select
from starlette.applications import Starlette
from starlette.routing import Route

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.ingest.controller import IngestController
from erivo.domains.ingest.limits import RateLimiter
from erivo.domains.ingest.service import IngestService
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Organization
from erivo.domains.outcomes.service import OutcomeService
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import Transaction
from erivo.domains.telemetry.spans import _segment_groups
from erivo.domains.telemetry.statistics import StatisticsRepository


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(DATABASE_URL="sqlite+aiosqlite:///:memory:")
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add(Project(id=1, organization_id=1, name="Example", slug="example"))

        async def load_key(project_id, key):
            return ProjectKey(project_id, True) if project_id == 1 and key == "key" else None

        buffer = ValkeyStreamBuffer(redis, "test", 100)
        await buffer.initialize()
        service = IngestService(
            ProjectKeyCache(load_key), RateLimiter(redis), buffer, OutcomeService(database, redis)
        )
        controller = IngestController(settings, service)
        app = Starlette(
            routes=[Route("/api/{project_id:int}/{kind}/", controller.__call__, methods=["POST"])]
        )
        storage = LocalStorage(tmp_path)
        pipeline = IngestPipelineService(
            database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://erivo.test"
        ) as client:
            yield client, buffer, pipeline, database
    finally:
        await redis.aclose()
        await database.dispose()


async def test_real_python_sdk_span_envelope(resources):
    client, buffer, pipeline, database = resources
    envelopes = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            envelopes.append(envelope)

    sdk = sentry_sdk.Client(
        dsn="http://key@erivo.test/1",
        transport=Capture,
        traces_sample_rate=1.0,
        default_integrations=False,
        auto_enabling_integrations=False,
        release="test-release",
        environment="test-env",
    )
    with sentry_sdk.isolation_scope() as scope:
        scope.set_client(sdk)
        with (
            sentry_sdk.start_span(name="checkout", attributes={"sentry.op": "http.server"}) as root,
            sentry_sdk.start_span(
                name="query", attributes={"token": "must-not-be-saved", "sentry.op": "db.query"}
            ) as child,
        ):
            pass
        sdk.close()

    assert len(envelopes) == 1
    [item] = envelopes[0].items
    assert item.headers["type"] == "span" and item.headers["item_count"] == 2
    assert item.payload.json["items"][0]["attributes"]["sentry.sdk.version"]["value"]
    response = await client.post(
        "/api/1/envelope/?sentry_key=key", content=envelopes[0].serialize()
    )
    assert response.status_code == 200
    entries = await buffer.take(10, 10)
    assert [entry.type for entry in entries] == ["span"]
    await pipeline.persist_batch(entries)
    await pipeline.persist_batch(entries)
    async with database.session() as session:
        [transaction] = (await session.scalars(select(Transaction))).all()
        assert transaction.trace_id == UUID(root.trace_id)
        assert transaction.span_id == root.span_id
        assert transaction.name == "checkout"
        assert transaction.op == "http.server"
        assert transaction.platform == "python"
        assert transaction.release == "test-release"
        assert transaction.environment == "test-env"
        assert transaction.started_at.replace(tzinfo=UTC) == root.start_timestamp
        [span] = transaction.spans
        assert span["span_id"] == child.span_id
        assert span["parent_span_id"] == root.span_id
        assert span["description"] == "query" and span["op"] == "db.query"
        assert span["data"]["token"] == "[Filtered]"
        assert "must-not-be-saved" not in str(span)


async def test_separate_items_merge_under_root_without_counting_child_durations(resources):
    client, buffer, pipeline, database = resources
    trace_id = uuid4().hex
    root_id, child_id, grandchild_id, remote_id, late_id = (str(n) * 16 for n in range(1, 6))
    start = datetime.now(UTC) - timedelta(seconds=10)

    async def send(span_id, parent, start_seconds, end_seconds, **fields):
        span = {
            "trace_id": trace_id,
            "span_id": span_id,
            "parent_span_id": parent,
            "start_timestamp": (start + timedelta(seconds=start_seconds)).isoformat(),
            "timestamp": (start + timedelta(seconds=end_seconds)).isoformat(),
        } | fields
        response = await client.post(
            "/api/1/envelope/?sentry_key=key", content=b'{}\n{"type":"span"}\n' + orjson.dumps(span)
        )
        assert response.status_code == 200
        entries = await buffer.take(10, 10)
        assert len(entries) == 1
        await pipeline.persist_batch(entries)
        await buffer.ack(entries)
        return entries[0]

    await send(grandchild_id, child_id, 2, 3)
    await send(child_id, root_id, 1, 4)
    async with database.session() as session:
        [partial] = (await session.scalars(select(Transaction))).all()
        assert partial.span_id == root_id and partial.duration_ms is None
        assert {span["span_id"] for span in partial.spans} == {child_id, grandchild_id}
        stable_id = partial.id
        summary = await StatisticsRepository(session).transactions(start, project_id=1)
        assert summary["p95_ms"] is None

    await send(root_id, remote_id, 0, 5, name="root", is_segment=True)
    late = await send(
        late_id,
        remote_id,
        2,
        4,
        attributes={"sentry.segment.id": {"type": "string", "value": root_id}},
    )
    writes = []

    def collect_writes(_conn, _cursor, statement, _params, _context, _executemany):
        if statement.lower().startswith(
            ("insert into transactions", "update transactions", "delete from transactions")
        ):
            writes.append(statement)

    event.listen(database.engine.sync_engine, "before_cursor_execute", collect_writes)
    try:
        await pipeline.persist_batch([replace(late, stream_id="100-0")])
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", collect_writes)
    assert writes == []
    async with database.session() as session:
        [transaction] = (await session.scalars(select(Transaction))).all()
        assert transaction.id == stable_id and transaction.parent_span_id == remote_id
        assert transaction.name == "root" and transaction.duration_ms == 5000
        assert [span["span_id"] for span in transaction.spans] == [child_id, grandchild_id, late_id]
        summary = await StatisticsRepository(session).transactions(start, project_id=1)
        assert summary["count"] == 1
        assert summary["p50_ms"] == summary["p95_ms"] == summary["p99_ms"] == 5000


@pytest.mark.parametrize("order", ["classic-first", "span-first", "same-batch"])
async def test_classic_event_keeps_its_id_when_it_collides_with_a_streamed_segment(
    resources, order
):
    client, buffer, pipeline, database = resources
    trace_id, other_trace = uuid4(), uuid4()
    root_id, child_id = "a" * 16, "b" * 16
    classic_id = uuid5(NAMESPACE_URL, f"erivo/span/1/{trace_id.hex}/{root_id}")
    now = datetime.now(UTC).timestamp()
    root = {
        "trace_id": trace_id.hex,
        "span_id": root_id,
        "is_segment": True,
        "name": "streamed root",
        "start_timestamp": now - 1,
        "timestamp": now,
    }
    classic = {
        "transaction": "classic",
        "type": "erivo.streamed_span",
        "root": {},
        "contexts": {"trace": {"trace_id": other_trace.hex, "span_id": root_id}},
        "start_timestamp": now - 3,
        "timestamp": now,
    }

    async def send(kind, payload, event_id=None):
        header = {"event_id": event_id.hex} if event_id else {}
        response = await client.post(
            "/api/1/envelope/?sentry_key=key",
            content=b"\n".join(map(orjson.dumps, [header, {"type": kind}, payload])),
        )
        assert response.status_code == 200

    async def persist(count):
        entries = await buffer.take(10, 10)
        assert len(entries) == count
        await pipeline.persist_batch(entries)
        await buffer.ack(entries)

    if order == "span-first":
        await send("span", root)
        await persist(1)
        async with database.session() as session:
            assert (await session.scalar(select(Transaction.id))) == classic_id
        await send("transaction", classic, classic_id)
        await persist(1)
    else:
        await send("transaction", classic, classic_id)
        if order == "classic-first":
            await persist(1)
        await send("span", root)
        await persist(1 if order == "classic-first" else 2)

    async with database.session() as session:
        stream_id = await session.scalar(
            select(Transaction.id).where(Transaction.trace_id == trace_id)
        )
    assert stream_id is not None and stream_id != classic_id

    child = root | {
        "span_id": child_id,
        "parent_span_id": root_id,
        "is_segment": False,
        "name": "child",
    }
    # Walk both traces: a classic payload cannot pass as a synthetic segment.
    await send(
        "span",
        {
            "items": [
                child,
                child | {"trace_id": other_trace.hex},
                child | {"span_id": "0" * 16},
                child | {"span_id": "a" * 100_000},
                child | {"span_id": [child_id]},
            ]
        },
    )
    await persist(1)
    async with database.session() as session:
        stored = {row.name: row for row in await session.scalars(select(Transaction))}
        assert stored["classic"].id == classic_id
        assert stored["classic"].payload == classic | {"type": "transaction"}
        assert stored["streamed root"].id == stream_id
        assert [span["span_id"] for span in stored["streamed root"].spans] == [child_id]
        assert [span["span_id"] for span in stored["classic"].spans] == [child_id]
        assert set(stored) == {"streamed root", "classic"}


@pytest.mark.parametrize(
    "order", ["classic-first", "span-first", "classic-first-in-batch", "span-first-in-batch"]
)
async def test_mixed_formats_count_one_transaction_per_project(resources, order):
    _, _, pipeline, database = resources
    async with database.transaction() as session:
        session.add(Project(id=2, organization_id=1, name="Other", slug="other"))

    now = datetime.now(UTC)
    trace_id, classic_id = uuid4(), uuid4()
    root_id, duplicate_id, child_id, late_id = (str(n) * 16 for n in range(1, 5))
    timing = {"start_timestamp": now.timestamp() - 3, "timestamp": now.timestamp()}
    classic_child = {"span_id": duplicate_id, "parent_span_id": root_id, "data": {"classic": True}}
    payload = {
        "type": "transaction",
        "transaction": "classic",
        "contexts": {"trace": {"trace_id": trace_id.hex, "span_id": root_id}},
        "spans": [classic_child],
    } | timing
    classic = Entry(1, "transaction", classic_id.hex, int(now.timestamp() * 1000), "", b"")
    classic = replace(classic, payload=orjson.dumps(payload), stream_id="1-0")
    root = {
        "trace_id": trace_id.hex,
        "span_id": root_id,
        "is_segment": True,
        "name": "root",
    } | timing

    def child(span_id, parent, **fields):
        return root | {"span_id": span_id, "parent_span_id": parent, "is_segment": False} | fields

    def stream(stream_id, *spans, project_id=1):
        return replace(
            classic,
            type="span",
            event_id=uuid4().hex,
            stream_id=stream_id,
            project_id=project_id,
            payload=orjson.dumps({"items": spans}),
        )

    first_children = [
        child(duplicate_id, root_id, data={"streamed": True}),
        child(child_id, root_id),
    ]
    streamed = stream("2-0", root, *first_children)
    other = stream("3-0", root, project_id=2)
    await pipeline.persist_batch([other])
    if order == "classic-first":
        await pipeline.persist_batch([classic])
        await pipeline.persist_batch([stream("2-0", *first_children)])  # No streamed root yet.
        async with database.session() as session:
            [row] = (
                await session.scalars(select(Transaction).where(Transaction.project_id == 1))
            ).all()
            assert row.id == classic_id
        await pipeline.persist_batch([stream("4-0", root)])
    elif order == "span-first":
        await pipeline.persist_batch([streamed])
        async with database.session() as session:
            assert (
                await session.scalar(select(Transaction.id).where(Transaction.project_id == 1))
                != classic_id
            )
        await pipeline.persist_batch([classic])
    else:
        batch = [classic, streamed] if order == "classic-first-in-batch" else [streamed, classic]
        await pipeline.persist_batch(batch)

    await pipeline.persist_batch([stream("5-0", child(late_id, child_id))])
    async with database.session() as session:
        owner, foreign = (
            await session.scalars(select(Transaction).order_by(Transaction.project_id))
        ).all()
        assert owner.project_id == 1 and owner.id == classic_id
        assert owner.name == "classic" and owner.duration_ms == 3000
        assert owner.payload == payload
        assert [span["span_id"] for span in owner.spans] == [duplicate_id, child_id, late_id]
        assert owner.spans[0] == classic_child
        assert foreign.project_id == 2 and foreign.name == "root" and foreign.spans == []
        summary = await StatisticsRepository(session).transactions(
            now - timedelta(seconds=10), project_id=1
        )
        assert summary["count"] == 1


def test_deep_parent_chain_and_bad_references_use_linear_lookup():
    class CountingSpans(dict):
        lookups = 0

        def __getitem__(self, key):
            self.lookups += 1
            return super().__getitem__(key)

    ids = [f"{index:016x}" for index in range(1, 10_001)]
    root = ids[0]
    chain = CountingSpans(
        (span_id, {"span_id": span_id, "parent_span_id": parent})
        for span_id, parent in zip(reversed(ids[1:]), reversed(ids[:-1]), strict=True)
    )
    chain[root] = {"span_id": root, "parent_span_id": "x" * 100_000, "segment_id": []}
    groups = _segment_groups(chain)
    assert set(groups) == {root}
    assert len(groups[root]) == len(ids)
    assert chain.lookups <= len(ids)

    # A cycle cannot make traversal repeat, and its representative is deterministic.
    chain[root]["parent_span_id"] = ids[-1]
    chain.lookups = 0
    assert set(_segment_groups(chain)) == {root}
    assert chain.lookups <= len(ids)


async def test_security_report_becomes_an_issue(resources):
    client, buffer, pipeline, database = resources
    report = {"csp-report": {"effective-directive": "script-src", "script-sample": "secret"}}
    assert (await client.post("/api/1/security/", json=report)).status_code == 401
    response = await client.post("/api/1/security/?sentry_key=key", json=report)
    assert response.status_code == 200
    entries = await buffer.take(10, 10)
    assert [entry.type for entry in entries] == ["security"]
    await pipeline.persist_batch(entries)
    async with database.session() as session:
        [issue] = (await session.scalars(select(Issue))).all()
        assert issue.title == "Content Security Policy violation: script-src"
