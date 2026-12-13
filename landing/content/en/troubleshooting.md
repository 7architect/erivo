# Troubleshooting

## Missing events

Check PUBLIC_URL from the sending device. Localhost inside a container refers to that container. Verify the project key, environment filter and SDK flush. A 413 suggests a proxy or ingest size limit. For a 503 check queue pressure before retrying.

## Queue recovery

Inspect worker logs and failed entries. Correct the cause before replaying one entry with `python -m erivo.domains.ingest.recovery replay STREAM_ID` inside the worker. Confirm processing before continuing.

```bash
docker compose logs --tail 100 worker
docker compose exec worker python -m erivo.domains.ingest.recovery list --limit 20
```
