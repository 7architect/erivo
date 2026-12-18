from datetime import UTC, datetime

import orjson
import zstandard

from erivo.domains.ingest.buffer import Entry
from erivo.domains.pipeline.normalize import normalize


def test_normalization_auto_ip_future_timestamp():
    now = datetime.now(UTC)
    entry = Entry(
        1,
        "event",
        "ab" * 16,
        int(now.timestamp() * 1000),
        "1.2.3.4",
        orjson.dumps(
            {
                "timestamp": "2099-01-01T00:00:00Z",
                "user": {"ip_address": "{{auto}}"},
                "tags": [["foo", "bar"]],
                "message": "failure",
                "breadcrumbs": {"values": [{"category": "navigation", "message": "opened page"}]},
            }
        ),
    )
    event = normalize(entry)
    assert event.timestamp == event.received
    assert event.tags["foo"] == "bar"
    payload = orjson.loads(zstandard.ZstdDecompressor().decompress(event.payload))
    assert payload["user"]["ip_address"] == "1.2.3.4"
    assert payload["breadcrumbs"]["values"][0]["category"] == "navigation"


def test_go_exception_list_is_normalized_before_grouping():
    values = [{"type": "*errors.errorString", "value": "go failure"}]
    entry = Entry(
        1, "event", "ab" * 16, 1730000000000, "127.0.0.1", orjson.dumps({"exception": values})
    )
    event = normalize(entry)
    payload = orjson.loads(zstandard.ZstdDecompressor().decompress(event.payload))
    assert payload["exception"] == {"values": values}
