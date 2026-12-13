# Installation options

Choose the deployment based on how much interruption and event loss your application can tolerate.

## Lite

One application process runs the web API, background jobs and queue. SQLite and files share a local volume. Use the [quick start](../) for local evaluation. For synthetic test data on a private host, use a separate checkout with a fresh volume and the demo profile.

```bash
docker compose -f compose.lite.yaml --profile demo up -d --build
```

Demo credentials are public. Keep this environment isolated. Never copy a demo database into production.

## Keep your data

The one-command installation stores the database, attachments and a random encryption key in the erivo-data volume. To change port, replace the first 8000 with 9000 and add `-e PUBLIC_URL=http://localhost:9000` before the image name. For a remote machine, use an SSH tunnel to reach localhost. Use Pro for public deployments.

## Update Lite

Wait for the queue to drain. Stop the container and back up the entire volume including the hidden .secret-key file. Treat this backup as a secret. Record the previous image digest for rollback. Run these commands, then repeat the quick start with the same volume.

```bash
docker stop erivo
docker pull ghcr.io/yaroslavlky/erivo:latest
docker rm erivo
```

Verify login and a saved issue. To roll back, restore the previous volume snapshot and image together. Never remove the volume to troubleshoot a failed login. Existing Compose deployments should keep their original configuration and SECRET_KEY. The image switches to standalone mode only when DATABASE_URL is absent.

## Pro

The Pro stack runs PostgreSQL 17 and Valkey 8 alongside API, worker and scheduler containers. The migration job must succeed before the roles start. [Install a versioned deployment](../production/) for public use.

The ingest API validates an envelope and acknowledges its queue write. Workers clean, group and persist events. The scheduler runs maintenance. Alert jobs and background processing can lag behind a healthy API.

## Analytics

Start with PostgreSQL. The optional `compose.analytics.yaml` overlay uses an image with pg_duckdb. Benchmark representative queries in staging, including memory and disk usage. Check extension compatibility before changing images on a database with existing data.
