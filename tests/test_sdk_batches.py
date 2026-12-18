from dataclasses import replace
from uuid import UUID, uuid4

import orjson
import pytest
import sentry_sdk
from sentry_sdk import logger
from sentry_sdk.envelope import Envelope
from sentry_sdk.session import Session as SDKSession
from sentry_sdk.transport import Transport
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.ingest.envelope import parse_envelope
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import CheckIn, LogRecord, Session, SessionAggregate


class CaptureTransport(Transport):
    def __init__(self):
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)


def sdk_entries(transport, item_type):
    entries = []
    for captured in transport.envelopes:
        envelope = parse_envelope(captured.serialize(), 1024**2, 20 * 1024**2)
        entries.extend(
            Entry(1, item.type, envelope.event_id, 1_767_225_600_000, "", bytes(item.payload))
            for item in envelope.items
            if item.type == item_type
        )
    return entries


def entry(item_type, data, delivery="1-0", *, project_id=1):
    return Entry(
        project_id,
        item_type,
        uuid4().hex,
        1_767_225_600_000,
        "",
        orjson.dumps(data),
        stream_id=delivery,
    )


@pytest.fixture
async def lite(tmp_path):
    settings = Settings(LITE_DATA_DIR=tmp_path)
    database = Database(settings)
    redis = create_valkey(settings.VALKEY_URL)
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="One", slug="one"),
                    Project(id=2, organization_id=1, name="Two", slug="two"),
                ]
            )
        storage = LocalStorage(str(tmp_path))
        buffer = ValkeyStreamBuffer(redis, "sdk-tests", 20)
        await buffer.initialize()
        pipeline = IngestPipelineService(
            database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
        )
        yield database, buffer, pipeline
    finally:
        await redis.aclose()
        await database.dispose()


async def test_sdk_log_batch_is_persisted_once_per_delivery(lite):
    database, buffer, pipeline = lite
    transport = CaptureTransport()
    with (
        sentry_sdk.isolation_scope() as scope,
        sentry_sdk.Client(
            transport=transport, default_integrations=False, traces_sample_rate=1.0
        ) as sdk,
    ):
        scope.set_client(sdk)
        with sentry_sdk.start_span(name="test batch") as span:
            for _ in range(2):
                logger.warning("same message", attributes={"token": "secret", "count": 2})
        sdk.flush()

    entries = sdk_entries(transport, "log")
    assert len(entries) == 1 and orjson.loads(entries[0].payload)["version"] == 2
    assert await buffer.put(entries)
    [delivery] = await buffer.take(10, 100)
    await pipeline.persist_batch([delivery, delivery])
    recovered = replace(delivery, stream_id="100-0", original_id=delivery.stream_id)
    await pipeline.persist_batch([recovered])
    async with database.session() as db:
        logs = list(await db.scalars(select(LogRecord)))
    assert len(logs) == 2 and logs[0].id != logs[1].id
    for log in logs:
        assert (log.body, log.level) == ("same message", "warn")
        assert (log.trace_id, log.span_id) == (UUID(span.trace_id), span.span_id)
        assert log.attributes["token"] == "[Filtered]"
        assert log.attributes["count"] == {"type": "integer", "value": 2}
        assert "secret" not in repr(log.payload)


def test_legacy_and_mixed_log_items():
    scrubber = Scrubber()
    trace_id = uuid4()
    span_id = "0123456789abcdef"
    legacy = {"message": "old format", "metadata": {"trace_id": trace_id.hex, "span_id": span_id}}
    [old] = IngestPipelineService._decode_telemetry(entry("log", legacy), scrubber).records
    assert isinstance(old, LogRecord)
    assert (old.body, old.trace_id, old.span_id) == ("old format", trace_id, span_id)

    data = {
        "version": 2,
        "items": [
            None,
            {},
            {
                "body": "",
                "attributes": {
                    "sentry.trace_id": {"type": "string", "value": trace_id.hex},
                    "sentry.span_id": {"type": "string", "value": span_id},
                },
            },
        ],
    }
    [log] = IngestPipelineService._decode_telemetry(entry("log", data), scrubber).records
    assert isinstance(log, LogRecord)
    assert (log.body, log.trace_id, log.span_id) == ("", trace_id, span_id)
    with pytest.raises(ValueError, match="No valid log records"):
        IngestPipelineService._decode_telemetry(entry("log", {"version": 2, "items": []}), scrubber)


def test_js_log_uses_emitting_span_attribute_as_fallback():
    trace_id = uuid4()
    span_id = "0123456789abcdef"
    explicit_span_id = "fedcba9876543210"
    item = {
        "body": "JS log",
        "trace_id": trace_id.hex,
        "attributes": {"sentry.trace.parent_span_id": {"type": "string", "value": span_id}},
    }
    data = {"version": 2, "items": [item, {**item, "span_id": explicit_span_id}]}
    fallback, explicit = IngestPipelineService._decode_telemetry(
        entry("log", data), Scrubber()
    ).records
    assert isinstance(fallback, LogRecord) and isinstance(explicit, LogRecord)
    assert (fallback.trace_id, fallback.span_id) == (trace_id, span_id)
    assert (explicit.trace_id, explicit.span_id) == (trace_id, explicit_span_id)


async def test_check_in_updates_only_matching_pending_check(lite):
    database, _, pipeline = lite
    check_id = uuid4()
    common = {"check_in_id": check_id.hex, "monitor_slug": "job"}
    started = entry("check_in", {**common, "status": "in_progress"})
    wrong_slug = entry("check_in", {**common, "monitor_slug": "other", "status": "error"}, "2-0")
    other_project = entry("check_in", {**common, "status": "error"}, "3-0", project_id=2)
    done = entry("check_in", {**common, "status": "ok", "duration": 1.275}, "4-0")
    await pipeline.persist_batch([started, wrong_slug, other_project, done])
    await pipeline.persist_batch([replace(started, stream_id="5-0"), done])
    async with database.session() as db:
        [check] = await db.scalars(select(CheckIn))
        assert (check.id, check.project_id, check.status, check.duration_ms) == (
            check_id,
            1,
            "ok",
            1275,
        )


async def test_sdk_session_updates_and_aggregates(lite):
    database, _, pipeline = lite
    transport = CaptureTransport()
    with sentry_sdk.Client(transport=transport, default_integrations=False) as sdk:
        sdk_session = SDKSession(did="user", release="app@1", environment="test")
        sdk.capture_session(sdk_session)
        sdk_session.update(status="crashed", errors=2, duration=0.25)
        sdk.capture_session(sdk_session)
        sdk.capture_session(SDKSession(release="app@1", session_mode="request"))
        sdk.flush()

    start, crash = sdk_entries(transport, "session")
    [aggregate] = sdk_entries(transport, "sessions")
    assert orjson.loads(aggregate.payload)["aggregates"][0]["exited"] == 1
    start = replace(start, stream_id="1-0")
    crash = replace(crash, stream_id="2-0")
    await pipeline.persist_batch([start, crash])
    await pipeline.persist_batch([replace(start, stream_id="3-0")])
    await pipeline.persist_batch([replace(aggregate, stream_id="4-0")])
    async with database.session() as db:
        [stored] = await db.scalars(select(Session))
        assert (stored.sid, stored.did, stored.status) == (str(sdk_session.sid), "user", "crashed")
        assert (stored.errors, stored.duration_ms) == (2, 250)
        assert (stored.release, stored.environment) == ("app@1", "test")
        assert stored.attributes == {"release": "app@1", "environment": "test"}
        [bucket] = await db.scalars(select(SessionAggregate))
        assert (bucket.release, bucket.exited, bucket.crashed) == ("app@1", 1, 0)


async def test_session_sequence_orders_partial_updates(lite):
    database, _, pipeline = lite
    sid = uuid4().hex
    first = entry(
        "session",
        {"sid": sid, "seq": 1, "status": "ok", "attrs": {"release": "app@1", "user_agent": "x"}},
    )
    second = entry("session", {"sid": sid, "seq": 2, "status": "ok", "errors": 3}, "2-0")
    await pipeline.persist_batch([first, second, replace(first, stream_id="3-0")])
    async with database.session() as db:
        [stored] = await db.scalars(select(Session))
        assert stored.payload["seq"] == 2
        assert stored.errors == 3
        assert stored.release == "app@1" and stored.attributes["user_agent"] == "x"
