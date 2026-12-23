# Choose an installation

| Goal | Start with | What persists |
| --- | --- | --- |
| Try a real SDK locally | [Lite](#lite) | SQLite, files and the encryption key in one Docker volume |
| Run a shared service | [Pro](production.md) | PostgreSQL, Valkey and file storage |
| Plan for losing a host | [Multi-node guide](https://github.com/yaroslavlky/erivo/tree/main/deploy/ha) | Depends on your database, queue and storage failover |

## Lite

Follow [Your first error](index.md) for a new instance. Lite runs the API, worker and scheduler in one process. A restart can discard events still in its memory queue.

If you already created the container, check its state and start it again if stopped.

```bash
docker ps -a --filter name=erivo
docker start erivo
docker logs --tail 50 erivo
```

For port 9000, use `-p 127.0.0.1:9000:8000` and add `-e PUBLIC_URL=http://localhost:9000` before the image name in the original command. Update the DSN in each sender. Localhost inside a container refers to that container.

### Keep your data during an update

1. Stop senders and wait until recent events are visible. Record the current image digest.
2. Stop Erivo and snapshot the whole `erivo-data` volume, including `.secret-key`. Keep a separate copy of the key if you set `SECRET_KEY` yourself.
3. Recreate the container with your chosen image version and the same volume and environment.
4. Sign in, open a saved issue and send another event. If verification fails, restore the previous volume snapshot and image together.

The standalone image selects Lite when `DATABASE_URL` is absent. Keep the original URL and key for existing Compose installations.

## Pro

Follow the [production deployment](production.md). The default stack uses PostgreSQL 17 and Valkey 8. Separate API, worker and scheduler containers start after migrations succeed. Plan for database, queue and file backups together.

Start with PostgreSQL for analytics. Test the optional `compose.analytics.yaml` overlay with representative queries and a separate database. Check extension compatibility, disk use and memory before switching images.
