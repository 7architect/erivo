"""Small synthetic fixtures for SDK formats exercised without an installed emitter."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4
from zlib import compress


def envelope(dsn: str, *items: tuple[str, object], event_id: str | None = None) -> bytes:
    header = {"dsn": dsn}
    if event_id is not None:
        header["event_id"] = event_id
    parts = [json.dumps(header).encode() + b"\n"]
    for kind, body in items:
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        parts += [json.dumps({"type": kind, "length": len(payload)}).encode() + b"\n"]
        parts += [payload + b"\n"]
    return b"".join(parts)


def breakpad(debug_id: UUID, symbol: str) -> tuple[bytes, dict[str, object]]:
    symbols = (
        f"MODULE Linux x86_64 {debug_id.hex.upper()}0 checkout\n"
        f"FILE 0 /src/{symbol}.cpp\n"
        f"FUNC 1000 20 0 {symbol}\n"
        "1000 20 42 0\n"
    )
    image = {
        "debug_id": str(debug_id),
        "arch": "x86_64",
        "image_addr": "0x400000",
        "image_size": 8192,
    }
    stack = {"frames": [{"instruction_addr": "0x401004"}]}
    return symbols.encode(), {
        "platform": "native",
        "debug_meta": {"images": [image]},
        "exception": {"values": [{"type": "Error", "stacktrace": stack}]},
    }


def legacy_feedback(event_id: str) -> dict[str, str]:
    return {"event_id": event_id, "name": "SDK Example", "comments": "Checkout feedback"}


def legacy_profile(transaction_id: str) -> dict[str, object]:
    return {
        "version": "1",
        "event_id": uuid4().hex,
        "timestamp": datetime.now(UTC).isoformat(),
        "platform": "python",
        "transaction": {"id": transaction_id, "name": "Example transaction"},
        "profile": {
            "frames": [{"function": "fixture_checkout", "filename": "checkout.py"}],
            "stacks": [[0]],
            "samples": [
                {"stack_id": 0, "thread_id": "1", "elapsed_since_start_ns": ns}
                for ns in ("10000000", "20000000")
            ],
        },
    }


def replay_recording(timestamp_ms: int, segment_id: int = 0) -> bytes:
    events = [
        {"type": 4, "timestamp": timestamp_ms, "data": {"width": 800, "height": 600}},
        {
            "type": 2,
            "timestamp": timestamp_ms + 1,
            "data": {
                "node": {"type": 0, "childNodes": [], "id": 1},
                "initialOffset": {"top": 0, "left": 0},
            },
        },
    ]
    return (
        json.dumps({"segment_id": segment_id}).encode()
        + b"\n"
        + compress(json.dumps(events).encode())
    )
