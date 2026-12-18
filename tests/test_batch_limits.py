import gzip
from unittest.mock import Mock
from uuid import uuid4

import httpx
import orjson
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from erivo.core.settings import Settings
from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache
from erivo.domains.ingest.buffer import Entry, InMemoryBuffer
from erivo.domains.ingest.controller import IngestController
from erivo.domains.ingest.limits import RateLimiter
from erivo.domains.ingest.outcomes import OutcomeSink
from erivo.domains.ingest.service import IngestService
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.pipeline.service import IngestPipelineService

MIB = 1024**2
LOG = {"body": "message"}
SPAN = {"trace_id": "a" * 32, "span_id": "b" * 16}
AGGREGATE = {"started": "2026-01-01T00:00:00Z", "exited": 1}


def decode(item_type, data, scrubber):
    entry = Entry(1, item_type, uuid4().hex, 0, "", orjson.dumps(data))
    return IngestPipelineService._decode_telemetry(entry, scrubber)


@pytest.mark.parametrize(
    ("item_type", "wrapper", "record"),
    [
        ("log", lambda items: {"version": 2, "items": items}, LOG),
        ("log", list, LOG),
        ("span", lambda items: {"version": 2, "items": items}, SPAN),
        (
            "sessions",
            lambda items: {"attrs": {"release": "app@1"}, "aggregates": items},
            AGGREGATE,
        ),
    ],
)
def test_count_limit_before_scrub_includes_malformed_records(item_type, wrapper, record):
    scrubber = Mock(spec=Scrubber)
    with pytest.raises(ValueError, match="limit: 1000"):
        decode(item_type, wrapper([record, *([None] * 1000)]), scrubber)
    scrubber.scrub.assert_not_called()

    batch = decode(item_type, wrapper([record] * 1000), Scrubber())
    if item_type == "span":
        assert len(next(iter(batch.spans.values()))) == 1000
    elif item_type == "sessions":
        assert batch.records[0].exited == 1000
    else:
        assert len(batch.records) == 1000


@pytest.fixture
async def ingest():
    async def load_key(project_id, key):
        return ProjectKey(project_id, True) if key == "key" else None

    buffer = InMemoryBuffer()
    service = IngestService(
        ProjectKeyCache(load_key), RateLimiter(Mock()), buffer, Mock(spec=OutcomeSink)
    )
    controller = IngestController(Settings(), service)
    app = Starlette(
        routes=[Route("/api/{project_id:int}/{kind}/", controller.__call__, methods=["POST"])]
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://erivo.test"
    ) as client:
        yield client, buffer


def frame(item_type, payload):
    header = orjson.dumps({"type": item_type, "length": len(payload), "item_count": 1})
    return header + b"\n" + payload + b"\n"


@pytest.mark.parametrize(
    ("item_type", "max_bytes"),
    [("log", MIB), ("span", 6 * MIB), ("session", MIB), ("sessions", MIB)],
)
async def test_ingest_caps_decompressed_bytes_without_parsing_payload(ingest, item_type, max_bytes):
    client, buffer = ingest
    url = "/api/1/envelope/?sentry_key=key"
    headers = {"Content-Encoding": "gzip"}
    # Malformed telemetry still reaches the worker if within the framing limit.
    payload = b"!" * max_bytes
    body = b"{}\n" + frame("event", b"{}") + frame(item_type, payload + b"!")
    response = await client.post(url, content=gzip.compress(body), headers=headers)
    assert response.status_code == 413
    assert (await buffer.stats())["length"] == 0

    response = await client.post(
        url, content=gzip.compress(b"{}\n" + frame(item_type, payload)), headers=headers
    )
    assert response.status_code == 200
    assert (await buffer.take(1, 50))[0].payload == payload


async def test_ingest_preserves_crash_replay_and_attachment_limits(ingest):
    client, buffer = ingest
    payloads = [
        ("event", b"{}"),
        ("replay_recording", b"r" * (6 * MIB + 1)),
        ("attachment", b"a" * (6 * MIB + 1)),
    ]
    body = b"{}\n" + b"".join(frame(item_type, payload) for item_type, payload in payloads)
    response = await client.post("/api/1/envelope/?sentry_key=key", content=body)
    assert response.status_code == 200
    assert [(entry.type, entry.payload) for entry in await buffer.take(3, 50)] == payloads


async def test_worker_count_limit_ignores_item_count_header(ingest):
    client, buffer = ingest
    payload = orjson.dumps({"items": [LOG] * 1001})
    response = await client.post(
        "/api/1/envelope/?sentry_key=key", content=b"{}\n" + frame("log", payload)
    )
    assert response.status_code == 200
    [entry] = await buffer.take(1, 50)
    with pytest.raises(ValueError, match="limit: 1000"):
        IngestPipelineService._decode_telemetry(entry, Scrubber())
