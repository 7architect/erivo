import json
from unittest.mock import Mock

import pytest

from scripts import speed_suite


@pytest.mark.parametrize(
    ("memory", "mib"), [("3145728B", 3), ("2048KiB / 4GiB", 2), ("1.5GiB", 1536)]
)
def test_container_memory_units(memory, mib):
    assert speed_suite.parse_memory(memory) == mib


@pytest.mark.parametrize(("length", "pending"), [(0, 1), (2, 0)])
def test_drain_rejects_pending_or_unprocessed_records(monkeypatch, length, pending):
    def command(args):
        if "XPENDING" in args:
            return f"{pending}\n123-0\n123-0\nconsumer\n1"
        return str(length if args[-1] == "ingest:events" else 0)

    monkeypatch.setattr(speed_suite, "run", command)
    with pytest.raises(TimeoutError, match=f"length={length} pending={pending}"):
        speed_suite.wait_for_stream(timeout=0)


def test_drain_reports_dead_letters_and_wait_time(monkeypatch):
    monkeypatch.setattr(speed_suite, "run", Mock(side_effect=["0", "0", "3"]))
    stats = speed_suite.wait_for_stream()
    assert stats["length"] == stats["pending"] == 0
    assert stats["dead"] == 3 and stats["drain_seconds"] >= 0


def test_report_uses_accepted_rps_and_observed_latency(tmp_path, monkeypatch):
    monkeypatch.setattr(speed_suite, "OUT", tmp_path)
    monkeypatch.setattr(speed_suite, "RAW", tmp_path)
    timings = {"p50_ms": 3.25, "p95_ms": 7.5, "p99_ms": 12.5}
    best = {**timings, "concurrency": 4, "rps": 50, "accepted_rps": 50, "status": {"200": 50}}
    saturated = {
        **timings,
        "concurrency": 100,
        "rps": 100,
        "accepted_rps": 10,
        "status": {"200": 10, "503": 90},
    }
    (tmp_path / "ingest.json").write_text(json.dumps([best, saturated]))
    (tmp_path / "pipeline.json").write_text(
        json.dumps([{"batch": 50, "eps": 200, "p50_batch_ms": 50, "p99_batch_ms": 60}])
    )
    (tmp_path / "api.json").write_text(
        json.dumps(
            [
                {**best, "endpoint": "issues", "requests": 50},
                {**best, "endpoint": "events", "requests": 50, "p99_ms": 87.6},
            ]
        )
    )
    speed_suite.write_report(
        {
            "hardware": {
                "platform": "test",
                "cpu_count": 2,
                "memory_bytes": 1024**3,
                "postgres": "test",
                "valkey": "test",
                "server_role": "all",
            },
            "stream_after_ingest": {"length": 0, "pending": 0, "dead": 0, "drain_seconds": 1.25},
        }
    )
    report = (tmp_path / "README.md").read_text()
    assert "503" in report and "90" in report
    summary = report.split("## Вывод")[1]
    assert "**50 RPS**" in summary and "**100 RPS**" not in summary
    assert "87.6" in summary and "1.25" in summary
