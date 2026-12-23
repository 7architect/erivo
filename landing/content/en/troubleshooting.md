# Troubleshooting

## Missing events

First identify where delivery stopped. Send a single [test exception](index.md) and note its ID, timestamp and project. Avoid repeating a failing request in a loop.

| Symptom | Next check |
| --- | --- |
| No outbound request | Check SDK initialization, sampling and the final flush. Rebuild a browser bundle after changing its DSN. |
| Connection refused or TLS error | Open `/health/ready` on the Erivo host from the sending network. Verify the DSN hostname and certificate. |
| HTTP 401 or 403 during ingest | Copy a fresh DSN from the intended project. Verify that the key and project accept events. |
| HTTP 413 | Compare the envelope and individual item sizes with the proxy and [ingest limits](configuration.md). Retry without the attachment. |
| HTTP 429 or 503 | Check quotas, rate limits and queue capacity. Honor the retry delay if provided. |
| HTTP 2xx but no issue | Clear status, project and environment filters, expand the period and search for the message. Check **Stats** for discarded or filtered events. |

A successful ingest response can precede database storage. On Lite, restarting before processing completes can lose buffered events. On Pro, follow the worker checks below.

## Queue keeps growing

Run from the Pro deployment directory.

```bash
./deploy/scripts/doctor.sh
docker compose logs --tail 100 worker
docker compose exec -T worker python -m erivo.domains.ingest.recovery list --limit 20
```

Check PostgreSQL availability, free space and the oldest pending message. A temporarily busy worker can catch up. Failed entries that have exhausted automatic retries appear in the final command's output.

Fix the reported error. Replace `STREAM_ID` with the exact `id` of one failed entry, including the hyphen.

```bash
docker compose exec -T worker python -m erivo.domains.ingest.recovery replay STREAM_ID
```

`Queued as` confirms requeueing. Verify processing in the worker logs and project before replaying another entry.

## Common surprises

- **Counts exceed the saved examples.** Check [sampling and retention](configuration.md) before assuming delivery failed.
- **The stack shows bundled JavaScript.** Verify that the deployed files contain the injected debug IDs and that [source maps](platforms.md) were uploaded to this project.
- **Lite fails after a move.** Restore the original volume including `.secret-key`, or supply the original `SECRET_KEY`. Keep a copy of the volume while diagnosing.
