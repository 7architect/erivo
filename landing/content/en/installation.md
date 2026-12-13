# Installation options

Choose the deployment based on how much interruption and event loss your application can tolerate.

## Lite

One application process runs the web API, background jobs and queue. SQLite and files share a local volume. Use the [quick start](../) for local evaluation. For synthetic test data on a private host, use a separate checkout with a fresh volume and the demo profile.

```bash
docker compose -f compose.lite.yaml --profile demo up -d --build
```

Demo credentials are public. Keep this environment isolated. Never copy a demo database into production.

## Pro

The Pro stack runs PostgreSQL 17 and Valkey 8 alongside API, worker and scheduler containers. The migration job must succeed before the roles start. [Install a versioned deployment](../production/) for public use.

The ingest API validates an envelope and acknowledges its queue write. Workers clean, group and persist events. The scheduler runs maintenance. Alert jobs and background processing can lag behind a healthy API.

## Analytics

Start with PostgreSQL. The optional `compose.analytics.yaml` overlay uses an image with pg_duckdb. Benchmark representative queries in staging, including memory and disk usage. Check extension compatibility before changing images on a database with existing data.
