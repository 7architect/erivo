---
name: erivo-performance-engineering
description: Measure Erivo Lite and Pro regressions in accepted RPS, pipeline EPS, p95/p99, RSS, CPU, backlog and SQL execution.
---

# Measure a regression

Record revision, profile, datastore versions, resource limits, role counts, data size, sampling and payload distribution. Identify the metric and budget first. The specification targets 1,500 RPS below 20 ms p99 and 2,000 EPS on two vCPUs. Establish results on comparable hardware.

`make bench` prints help. These commands write data. Use a disposable project, full envelope endpoint and public DSN key. Check DATABASE_URL and VALKEY_URL before running the pipeline.

```bash
uv run --locked python -m scripts.bench_ingest --url "${ENVELOPE_URL:?}" --key "${PUBLIC_KEY:?}" -n 10000 --concurrency 100
uv run --locked python -m scripts.bench_pipeline --project "${PROJECT_ID:?}" -n 10000 --batch 500
```

1. Warm up both builds and repeat from equivalent initial state. Save each JSON result and the spread. During sustained load track RSS, CPU, errors, pending entries and drain time.
2. Compare accepted_rps alongside HTTP statuses and p95/p99. The second script calls persist_batch directly. Its percentiles measure batches and RSS belongs to the benchmark process. Measure end-to-end delay separately through API readback.
3. Distinguish quota responses from buffer failures and backlog growth from HTTP latency. Correlate CPU profiles with pool waits, locks and slow query plans. Change one confirmed factor and rerun.

Report raw values, percentage change and the budget decision. Mark inconclusive differences when run-to-run variation obscures the effect.
