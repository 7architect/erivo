import asyncio
import gzip
import zlib

import pytest

from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache, public_key
from erivo.domains.ingest.buffer import Entry, InMemoryBuffer
from erivo.domains.ingest.compression import decompress
from erivo.domains.ingest.envelope import EnvelopeError, TooLargeError, parse_envelope

EID = "c1bfa4471b9d4e67a9ff0b175abca73c"


def test_envelope_binary_and_unknown():
    raw = (
        b'{"event_id":"'
        + EID.encode()
        + b'"}\n{"type":"event"}\n{}\n{"type":"attachment","length":3}\na\nb\n{"type":"future"}\n{}'
    )
    e = parse_envelope(raw, 100, 100)
    assert e.event_id == EID
    assert [(i.type, bytes(i.payload)) for i in e.items] == [
        ("event", b"{}"),
        ("attachment", b"a\nb"),
        ("future", b"{}"),
    ]


def test_bad_length():
    with pytest.raises(EnvelopeError):
        parse_envelope(b'{}\n{"type":"event","length":100}\n{}', 100, 100)


def test_oversized_payload():
    with pytest.raises(TooLargeError):
        parse_envelope(b'{}\n{"type":"event"}\n{}', 1, 100)


@pytest.mark.parametrize("encoding,encoder", [("gzip", gzip.compress), ("deflate", zlib.compress)])
def test_compression_limit(encoding, encoder):
    compressed = encoder(b"a" * 10000)
    with pytest.raises(TooLargeError):
        decompress(compressed, encoding, 10)
    assert decompress(compressed, encoding, 10000) == b"a" * 10000


async def test_cache_singleflight():
    calls = 0

    async def loader(pid, key):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return ProjectKey(pid, True)

    cache = ProjectKeyCache(loader)
    assert all(x.active for x in await asyncio.gather(*[cache.get(1, "key") for _ in range(20)]))
    assert calls == 1
    cache.invalidate(1)
    await cache.get(1, "key")
    assert calls == 2


async def test_buffer_duplicate():
    buffer = InMemoryBuffer()
    entry = Entry(1, "event", EID, 0, "", b"{}")
    assert await buffer.put([entry])
    assert not await buffer.put([entry])
    assert await buffer.take(10, 20) == [entry]


def test_auth_priority():
    assert (
        public_key("Sentry sentry_version=7, sentry_key=header", "query", "https://dsn@host/1")
        == "header"
    )


def test_real_python_sdk_fixture():
    from pathlib import Path

    path = Path(__file__).parent / "fixtures" / "envelopes" / "python-sdk.envelope"
    data = path.read_bytes()
    envelope = parse_envelope(data, 1024 * 1024, 20 * 1024 * 1024)
    assert any(i.type == "event" for i in envelope.items)
    assert (
        decompress(path.with_suffix(".envelope.gz").read_bytes(), "gzip", 20 * 1024 * 1024) == data
    )


@pytest.mark.parametrize("encoding", ["", "identity", "Identity"])
async def test_plain_body_stays_on_loop_and_enforces_stream_limit(monkeypatch, encoding):
    from starlette.requests import Request

    from erivo.domains.ingest.compression import read_body

    def request():
        chunks = iter([b"abc", b"def"])

        async def receive():
            chunk = next(chunks)
            return {"type": "http.request", "body": chunk, "more_body": chunk == b"abc"}

        headers = [(b"content-encoding", encoding.encode())] if encoding else []
        return Request({"type": "http", "headers": headers}, receive)

    def unexpected_offload(*args):
        pytest.fail("uncompressed data does not require a decompression thread")

    monkeypatch.setattr(asyncio, "to_thread", unexpected_offload)
    assert await read_body(request(), 6) == b"abcdef"
    with pytest.raises(TooLargeError):
        await read_body(request(), 5)
