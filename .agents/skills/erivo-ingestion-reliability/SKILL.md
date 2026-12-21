---
name: erivo-ingestion-reliability
description: Diagnose dropped or repeated Erivo events and backpressure across SDK envelopes, Valkey Streams, commit, ACK, reclaim and dead letters.
---

# Delivery and replay

Trace `erivo/domains/ingest/buffer.py`, `erivo/domains/ingest/recovery.py` and `erivo/domains/pipeline/service.py`. For one project and event_id reconcile HTTP status, stream entry, pending state, receipt, occurrence, payload and issue counts.

| Scenario | Expected result |
| --- | --- |
| Buffer full or unavailable | 503 with Retry-After. A later valid retry can succeed. Dedup, length check and XADD are atomic. Quota exhaustion returns 429 |
| Worker stops before commit | Rollback without ACK. Another worker reclaims the pending entry |
| ACK lost after commit | Receipt prevents a second increment of times_seen or buckets even when sampling discarded the payload |
| Invalid item | Batch splitting preserves neighbors. Terminal ACK follows successful persistence to ingest:dead |
| Shared ID | Distinct replay segments and check-in updates survive dedup |

```bash
uv run --locked python -m pytest -q tests/test_ingest.py tests/test_reliability.py tests/test_occurrence_replay.py tests/test_sampling_diversity.py tests/test_batch_limits.py
uv run --locked python -m pytest -q tests/test_integration.py::test_ingest_pipeline_and_repeat
```

The second command requires Docker. For actual reclaim, follow `docs/scale.md` with cached images and run `.venv/bin/python -u -m scripts.scale_check --events 256 --groups 64 --concurrency 16`. Wait for ID, counter and queue assertions. The script kills its own worker before commit and separately replays a committed entry.

Correct ordering or dedup at the first divergence. Preserve pending evidence. Report post-commit best-effort effects and Lite's volatile buffer separately.
