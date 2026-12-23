# Size a deployment

Measure the time from the first SDK request to a searchable issue. Ingest can accept data faster than workers store it. A fast HTTP response alone tells you little about sustained capacity.

## Reproduce

1. Use a disposable machine. Record CPU and memory limits, disk type, Erivo image, PostgreSQL and Valkey versions.
2. Start with the [benchmark instructions](https://github.com/yaroslavlky/erivo/tree/main/speed-test) in the checkout. Run `make speed-test` from the repository root.
3. Repeat with your event mix, including attachments and traces where applicable. Keep concurrency, retention and sampling fixed across runs.
4. Stop sending, wait for the queue to drain and verify that the expected issues are searchable.

## Read the results

| Measurement | What to watch |
| --- | --- |
| Responses per second and p95 latency | How much traffic ingest accepts and how long slower requests take |
| Accepted, filtered, failed and processed counts | Whether the work reached the expected outcome |
| Age of the oldest queued entry | Whether processing falls behind under steady load |
| Memory across all containers and disk growth | Capacity needed for normal traffic, bursts and backups |

[Published runs](https://github.com/yaroslavlky/erivo/blob/main/docs/scale.md) include constrained CPU and worker recovery tests. Treat the results as examples for that hardware. The repository has no direct Sentry throughput measurement. Compare deployments with the same workload and account for every service.
