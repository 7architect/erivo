import zlib
from datetime import UTC, datetime
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

import orjson

from erivo.domains.ingest.buffer import Entry
from erivo.domains.ingest.recording_limits import (
    RECORDING_DECODED_BYTES,
    RECORDING_HEADER_BYTES,
    RECORDING_ITEM_LIMITS,
)
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.telemetry.models import ProfileRecord, ReplaySegment
from erivo.domains.telemetry.replay_dom import sanitize_events


def _json(data: bytes, *, compressed: bool = False) -> Any:
    if compressed and not data.lstrip().startswith((b"[", b"{")):
        decoder = zlib.decompressobj(zlib.MAX_WBITS | 32)  # zlib or gzip
        data = decoder.decompress(data, RECORDING_DECODED_BYTES + 1)
        if len(data) <= RECORDING_DECODED_BYTES and (decoder.unused_data or not decoder.eof):
            raise ValueError("Invalid compressed item")
    if len(data) > RECORDING_DECODED_BYTES:
        raise ValueError("Decoded item too large")
    # PostgreSQL JSONB cannot represent NUL, unlike the SQLite JSON adapter.
    if b"\\u0000" in data:
        raise ValueError("NUL in item")
    return orjson.loads(data)


def _object(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _timestamp(value: Any, fallback: datetime) -> datetime:
    try:
        if type(value) in (float, int):
            return datetime.fromtimestamp(value, UTC)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        pass
    return fallback


def _rrweb_payload(payload: bytes) -> dict[str, Any]:
    try:
        raw = _json(payload)
    except orjson.JSONDecodeError:
        end = payload.find(b"\n", 0, RECORDING_HEADER_BYTES)
        if end == -1:
            raise ValueError("Missing recording header") from None
        header = _object(_json(payload[:end]))
        if "segment_id" not in header:
            raise ValueError("Missing recording segment ID") from None
        events = _json(payload[end + 1 :], compressed=True)
        if not isinstance(events, list):
            raise ValueError("Invalid recording body") from None
        return header | {"events": events}
    if isinstance(raw, list):
        return {"events": raw}
    return _object(raw)


def _origin(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value[:2048])
        host = parsed.hostname
        if parsed.scheme in ("http", "https") and host:
            return f"{parsed.scheme}://{host}"
    except ValueError:
        pass
    return None


def _replay_metadata(data: dict[str, Any], received: datetime) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key in ("platform", "release", "environment", "replay_type"):
        if isinstance(data.get(key), str):
            clean[key] = data[key][:512]
    for key in ("timestamp", "replay_start_timestamp"):
        if key in data:
            clean[key] = _timestamp(data[key], received).isoformat()
    for key in ("error_ids", "trace_ids"):
        clean[key] = [uid.hex for value in _list(data.get(key))[:1000] if (uid := _uuid(value))]
    urls = _list(data.get("urls")) or [data.get("url")]
    if origins := list(dict.fromkeys(host for url in urls[:100] if (host := _origin(url)))):
        clean.update(url=origins[0], urls=origins)
    return clean


def parse_replay(entry: Entry, scrubber: Scrubber) -> ReplaySegment | None:
    if len(entry.payload) > RECORDING_ITEM_LIMITS[entry.type]:
        return None
    recording = entry.type == "replay_recording"
    try:
        data = _rrweb_payload(entry.payload) if recording else _object(_json(entry.payload))
        replay_id = (
            _uuid(data.get("replay_id")) or _uuid(data.get("event_id")) or _uuid(entry.event_id)
        )
        segment_id = data.get("segment_id", data.get("segment", 0))
        if isinstance(segment_id, str) and segment_id.isascii() and len(segment_id) <= 10:
            segment_id = int(segment_id, 10)
        if (
            not data
            or replay_id is None
            or type(segment_id) is not int
            or not 0 <= segment_id < 2**31
        ):
            return None
        received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
        timestamp = _timestamp(data.get("timestamp"), received)
        clean: dict[str, Any] = {"replay_id": replay_id.hex, "segment_id": segment_id}
        if recording:
            raw_events = data.get("events")
            if not isinstance(raw_events, list):
                return None
            events = sanitize_events(cast(list[Any], raw_events))
            if not events and raw_events:
                return None
            clean["events"] = events
            if "timestamp" not in data and events:
                timestamp = _timestamp(events[0]["timestamp"] / 1000, received)
        else:
            clean.update(_replay_metadata(data, received))
        clean = scrubber.scrub(clean)
        if len(orjson.dumps(clean)) > RECORDING_DECODED_BYTES:
            return None
        return ReplaySegment(
            project_id=entry.project_id,
            replay_id=replay_id,
            segment_id=segment_id,
            kind="recording" if recording else "event",
            timestamp=timestamp,
            payload=clean,
            received_at=received,
        )
    except (ValueError, zlib.error, RecursionError, orjson.JSONEncodeError):
        return None


def _profile_string(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value[:512] if isinstance(value, str) and value else None


def parse_profile(entry: Entry, scrubber: Scrubber) -> ProfileRecord | None:
    if len(entry.payload) > RECORDING_ITEM_LIMITS[entry.type]:
        return None
    try:
        raw = _object(_json(entry.payload, compressed=True))
        if not raw:
            return None
        received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
        profiler_id = _uuid(raw.get("profiler_id"))
        chunk_id = _uuid(raw.get("chunk_id"))
        if entry.type == "profile_chunk" and (profiler_id is None or chunk_id is None):
            return None

        transaction = _object(raw.get("transaction"))
        if not transaction:
            transactions = _list(raw.get("transactions"))
            transaction = _object(transactions[0]) if transactions else {}
        transaction_id = _uuid(raw.get("transaction_id")) or _uuid(transaction.get("id"))
        profile = _object(raw.get("profile")) or raw
        frames, stacks, samples = (
            _list(profile.get(key)) for key in ("frames", "stacks", "samples")
        )
        if (
            len(frames) > 20_000
            or len(stacks) > 20_000
            or len(samples) > 100_000
            or any(len(_list(stack)) > 256 for stack in stacks)
            or sum(len(_list(stack)) for stack in stacks) > 200_000
        ):
            return None
        # Native formats without sample tables remain available as metadata. Do not retain
        # opaque encoded traces: they cannot be scrubbed and are not usable by the player.
        data = scrubber.scrub(
            {
                key: value
                for key, value in raw.items()
                if key not in ("user", "user_id", "request", "sampled_profile", "android_trace")
            }
        )
        if profiler_id is not None and chunk_id is not None:
            identifier = uuid5(
                NAMESPACE_URL, f"erivo/profile/{entry.project_id}/{profiler_id}/{chunk_id}"
            )
            data.update(profiler_id=profiler_id.hex, chunk_id=chunk_id.hex)
        else:
            identifier = _uuid(entry.event_id)
            if identifier is None:
                return None
        first_sample = _object(samples[0]) if samples else {}
        timestamp = _timestamp(
            raw.get("timestamp", raw.get("start_timestamp")),
            _timestamp(first_sample.get("timestamp"), received),
        )
        if len(orjson.dumps(data)) > RECORDING_DECODED_BYTES:
            return None
        return ProfileRecord(
            id=identifier,
            project_id=entry.project_id,
            transaction_id=transaction_id,
            timestamp=timestamp,
            platform=_profile_string(data, "platform"),
            release=_profile_string(data, "release"),
            environment=_profile_string(data, "environment"),
            payload=data,
            received_at=received,
        )
    except (ValueError, zlib.error, RecursionError, orjson.JSONEncodeError):
        return None
