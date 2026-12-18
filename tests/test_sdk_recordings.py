import gzip
import zlib
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import httpx
import orjson
import pytest
from sqlalchemy import select
from starlette.applications import Starlette
from starlette.routing import Route

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.ingest.controller import IngestController
from erivo.domains.ingest.limits import RateLimiter
from erivo.domains.ingest.outcomes import OutcomeSink
from erivo.domains.ingest.recording_limits import RECORDING_DECODED_BYTES, RECORDING_ITEM_LIMITS
from erivo.domains.ingest.service import IngestService
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.ingest import parse_telemetry
from erivo.domains.telemetry.models import ProfileRecord, ReplaySegment
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.service import TelemetryService

TIMESTAMP = 1710958503
USER = AuthenticatedUser(1, "admin@example.test", True, 1, ["event:read"])
EVENTS = [
    {"type": 4, "timestamp": TIMESTAMP * 1000, "data": {"href": "https://private.test/?token=xyz"}},
    {
        "type": 2,
        "timestamp": TIMESTAMP * 1000 + 1,
        "data": {
            "node": {
                "type": 0,
                "id": 1,
                "childNodes": [
                    {
                        "type": 2,
                        "id": 2,
                        "tagName": "input",
                        "attributes": {"value": "bank account"},
                    },
                    {"type": 3, "id": 3, "textContent": "patient name"},
                    {
                        "type": 2,
                        "id": 4,
                        "tagName": "iframe",
                        "attributes": {
                            "src": "https://tracker.test",
                            "onload": "test()",
                        },
                    },
                ],
            },
        },
    },
    {
        "type": 3,
        "timestamp": TIMESTAMP * 1000 + 2,
        "data": {
            "source": 5,
            "id": 2,
            "text": "a private value",
            "isChecked": True,
        },
    },
    {"type": 5, "timestamp": TIMESTAMP * 1000 + 3, "data": {"payload": "private breadcrumb"}},
]
SAMPLES = {
    "frames": [{"function": "leaf"}, {"function": "caller"}],
    "stacks": [[0, 1]],
    "samples": [{"stack_id": 0, "thread_id": "1", "timestamp": TIMESTAMP}],
}


def framed(item_type, data, envelope_id):
    return (
        orjson.dumps({"event_id": envelope_id.hex})
        + b"\n"
        + orjson.dumps({"type": item_type, "length": len(data)})
        + b"\n"
        + data
        + b"\n"
    )


def recording(data, segment=0):
    return orjson.dumps({"segment_id": segment}) + b"\n" + data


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
                    Project(
                        id=1,
                        organization_id=1,
                        name="One",
                        slug="one",
                        settings={
                            "scrub": {"email": True},
                        },
                    ),
                    Project(id=2, organization_id=1, name="Two", slug="two"),
                ]
            )
        buffer = ValkeyStreamBuffer(redis, "sdk-recordings", 300)
        await buffer.initialize()
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            database, buffer, storage, Symbolicator(database, storage, settings), redis, settings
        )

        async def load_key(project_id, key):
            return ProjectKey(project_id, True) if key == "key" else None

        ingest = IngestController(
            settings,
            IngestService(
                ProjectKeyCache(load_key), RateLimiter(redis), buffer, Mock(spec=OutcomeSink)
            ),
        )
        app = Starlette(
            routes=[Route("/api/{project_id:int}/{kind}/", ingest.__call__, methods=["POST"])]
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://erivo.test"
        ) as client:
            yield client, buffer, pipeline, database
    finally:
        await redis.aclose()
        await database.dispose()


async def post(client, kind, data, envelope_id, project=1):
    return await client.post(
        f"/api/{project}/envelope/?sentry_key=key",
        content=gzip.compress(framed(kind, data, envelope_id)),
        headers={"Content-Encoding": "gzip"},
    )


async def test_separate_recording_and_event_share_a_segment(lite):
    client, buffer, pipeline, database = lite
    replay_id = uuid4()
    body = recording(zlib.compress(orjson.dumps(EVENTS)))
    for _ in range(2):
        assert (await post(client, "replay_recording", body, replay_id)).status_code == 200
    assert (
        await post(
            client,
            "replay_event",
            orjson.dumps(
                {
                    "replay_id": replay_id.hex,
                    "segment_id": 0,
                    "timestamp": TIMESTAMP,
                    "urls": ["https://username:secret@shopping.test/user?token=paste"],
                    "user": {"email": "patient@example.test"},
                }
            ),
            replay_id,
        )
    ).status_code == 200
    entries = await buffer.take(10, 200)
    assert len(entries) == 2
    await pipeline.persist_batch(entries)
    await pipeline.persist_batch(entries)  # receipts + uniqueness on replay ID and segment kind

    service = TelemetryService(database)
    page = await service.replays(USER, "example", "one")
    assert [(item.replay_id, item.segment_count) for item in page.items] == [(replay_id, 1)]
    replay = await service.replay(USER, "example", "one", replay_id)
    metadata, playback = replay.segments
    assert metadata.payload["url"] == "https://shopping.test"
    assert "user" not in metadata.payload
    assert playback.timestamp.replace(tzinfo=UTC) == datetime.fromtimestamp(TIMESTAMP, UTC)
    meta, snapshot, input_event = playback.payload["events"]
    assert meta["data"]["href"] == "about:blank"
    field, text, frame = snapshot["data"]["node"]["childNodes"]
    assert field["attributes"]["value"] == text["textContent"] == "[Filtered]"
    assert frame["tagName"] == "div" and frame["attributes"] == {}
    assert input_event["data"]["text"] == "[Filtered]"
    async with database.session() as session:
        stored = [row.payload for row in (await session.scalars(select(ReplaySegment))).all()]
    assert not any(val in orjson.dumps(stored) for val in (b"patient", b"tracker", b"bank account"))
    with pytest.raises(DomainError) as error:
        await service.replay(USER, "example", "two", replay_id)
    assert error.value.status == 404


async def test_chunks_are_project_scoped_idempotent_and_filterable(lite):
    client, buffer, pipeline, database = lite
    first, second, profiler, txn = (uuid4() for _ in range(4))
    raw = {
        "version": "2",
        "profiler_id": profiler.hex,
        "platform": "javascript",
        "release": "v1",
        "profile": SAMPLES | {"thread_metadata": {"1": {"name": "private@example.test"}}},
        "user": {"id": "patient"},
        "password": "never persist",
    }
    for chunk, project in ((first, 1), (first, 1), (second, 1), (first, 2)):
        body = gzip.compress(orjson.dumps(raw | {"chunk_id": chunk.hex}))
        assert (await post(client, "profile_chunk", body, uuid4(), project)).status_code == 200
    legacy_id = uuid4()
    legacy = {"version": "1", "transactions": [{"id": txn.hex}], "profile": SAMPLES}
    assert (await post(client, "profile", orjson.dumps(legacy), legacy_id)).status_code == 200
    await pipeline.persist_batch(await buffer.take(10, 200))

    service = TelemetryService(database)
    found = await service.profiles(USER, "example", "one", limit=1, profiler_id=profiler)
    later = await service.profiles(USER, "example", "one", profiler_id=profiler, cursor=found.next)
    assert {row.chunk_id for row in found.items + later.items} == {first, second}
    chunk = await service.profile(USER, "example", "one", found.items[0].id)
    assert chunk.profiler_id == profiler
    assert chunk.timestamp.replace(tzinfo=UTC) == datetime.fromtimestamp(TIMESTAMP, UTC)
    assert chunk.payload["profile"]["frames"] == SAMPLES["frames"]
    assert chunk.payload["profile"]["stacks"] == SAMPLES["stacks"]
    assert chunk.payload["profile"]["samples"] == SAMPLES["samples"]
    assert chunk.payload["profile"]["thread_metadata"]["1"]["name"] == "[Filtered]"
    assert "user" not in chunk.payload and chunk.payload["password"] == "[Filtered]"
    previous = await service.profile(USER, "example", "one", legacy_id)
    assert previous.transaction_id == txn and previous.profiler_id is None
    other = await service.profiles(USER, "example", "two", profiler_id=profiler)
    assert len(other.items) == 1 and other.items[0].id not in {
        row.id for row in found.items + later.items
    }
    with pytest.raises(DomainError) as error:
        await service.profile(USER, "example", "two", chunk.id)
    assert error.value.status == 404


@pytest.mark.parametrize("kind", RECORDING_ITEM_LIMITS)
async def test_wire_limits_after_outer_decompression(lite, kind):
    client, buffer, _, _ = lite
    reply = await post(client, kind, b"!" * (RECORDING_ITEM_LIMITS[kind] + 1), uuid4())
    assert reply.status_code == 413
    assert (await buffer.stats())["length"] == 0


@pytest.mark.parametrize(
    "body",
    [
        recording(zlib.compress(b"[" + b" " * RECORDING_DECODED_BYTES + b"]")),
        recording(zlib.compress(orjson.dumps(EVENTS))[:-1]),
        recording(zlib.compress(orjson.dumps(EVENTS)) + b"extra"),
        recording(orjson.dumps(EVENTS), 2**31),
        recording(orjson.dumps([None] * 20_001)),
        b'{"pad":"' + b"a" * 4096 + b'","segment_id":1}\n[]',
    ],
)
def test_invalid_recording_rejected(body):
    entry = Entry(1, "replay_recording", uuid4().hex, 0, "", body)
    assert parse_telemetry(entry, Scrubber()) is None


def test_uncompressed_and_legacy_recordings():
    body = orjson.dumps(EVENTS)
    entry = Entry(1, "replay_recording", uuid4().hex, 0, "", recording(body, 3))
    for payload, segment_id in (
        (entry.payload, 3),
        (body, 0),
        (
            orjson.dumps(
                {
                    "events": EVENTS,
                    "segment": "4",
                }
            ),
            4,
        ),
    ):
        replay = parse_telemetry(replace(entry, payload=payload), Scrubber())
        assert isinstance(replay, ReplaySegment)
        assert replay.segment_id == segment_id
        assert len(replay.payload["events"]) == 3


def test_invalid_profile_chunk_and_bounded_stacks():
    entry = Entry(1, "profile_chunk", uuid4().hex, 0, "", b"{}")
    assert parse_telemetry(entry, Scrubber()) is None
    bomb = gzip.compress(b'{"sampled_profile":"' + b"A" * RECORDING_DECODED_BYTES + b'"}')
    assert parse_telemetry(replace(entry, type="profile", payload=bomb), Scrubber()) is None
    legacy = replace(entry, type="profile", payload=orjson.dumps(SAMPLES))
    parsed = parse_telemetry(legacy, Scrubber())
    assert isinstance(parsed, ProfileRecord) and parsed.payload == SAMPLES
    payload = orjson.dumps(SAMPLES | {"stacks": [[0] * 257]})
    assert parse_telemetry(replace(legacy, payload=payload), Scrubber()) is None


async def test_replay_cursor_keeps_segment_kinds_together(lite):
    _, _, _, database = lite
    replay_id = uuid4()
    now = datetime.now(UTC)
    async with database.transaction() as session:
        await TelemetryRepository(session).save(
            [
                ReplaySegment(
                    project_id=1,
                    replay_id=replay_id,
                    segment_id=n,
                    kind=kind,
                    timestamp=now,
                    received_at=now,
                    payload={"events": EVENTS},
                )
                for n in range(101)
                for kind in ("event", "recording")
            ]
        )
    service = TelemetryService(database)
    first = await service.replay(USER, "example", "one", replay_id)
    assert len(first.segments) == 200 and first.next_segment == 99
    last = await service.replay(USER, "example", "one", replay_id, first.next_segment)
    assert [(row.segment_id, row.kind) for row in last.segments] == [
        (100, "event"),
        (100, "recording"),
    ]
    assert last.next_segment is None
