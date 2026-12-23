# Production deployment

This guide covers a single Linux host running Erivo Pro behind a TLS proxy. The host is a single point of failure.

Before you expose a public endpoint, [test the SDK locally](index.md). For multiple hosts, follow the [multi-node deployment notes](https://github.com/yaroslavlky/erivo/tree/main/deploy/ha).

## Prepare a server

Install Docker Engine with Compose v2, Bash, OpenSSL, curl, tar, flock and sha256sum. Point a DNS record at the server. Permit HTTP and HTTPS to the reverse proxy. Keep PostgreSQL, Valkey and port 8000 private.

Estimate disk use by replaying a representative hour on staging. Measure database growth, files and queue size independently. Multiply daily growth by retention days, then reserve room for bursts, indexes, backups and migrations. Monitor free space and set a low-space alert outside Erivo.

## Install a release

Download `erivo-deploy.tar.gz` and its matching `.sha256` file from the same [GitHub release](https://github.com/yaroslavlky/erivo/releases). Select a release that includes the deployment package and has a pullable image. In a new directory containing those files, use your domain and administrator email.

```bash
sha256sum -c erivo-deploy.tar.gz.sha256 && tar -xzf erivo-deploy.tar.gz
```

Continue only after checksum verification and extraction both succeed. Use an HTTPS origin without a trailing slash.

```bash
./deploy/scripts/install.sh https://errors.example.org admin@example.org
./deploy/scripts/doctor.sh
```

Stop if verification fails. The installer generates secrets in `.env`, pulls the pinned image and prompts for an administrator password. Keep the environment file private, encrypted in backups and out of Git.

## HTTPS

For Caddy on the host, replace the hostname below, validate the Caddyfile and reload Caddy. Allow automatic certificate renewal. For Nginx use the [deployment templates](https://github.com/yaroslavlky/erivo/tree/main/deploy).

```
errors.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

Set request body limits to match ingestion policy. Disable buffering on `/api/stream/`. With a CDN, require verified TLS to the origin and bypass caching for API, stream and authentication requests. Check the public endpoint before entering any credentials.

```bash
curl -fsS https://errors.example.org/health/ready
docker compose ps
```

## Check the full path

1. Sign in, create a project and confirm that the DSN uses the public HTTPS address.
2. [Send a test exception](platforms.md) from another host. Open it in **Issues** and check its release and environment.
3. Configure an alert and confirm delivery to a test channel.
4. Review [retention and access settings](configuration.md) before adding traffic.

## Queue health and storage

Run `./deploy/scripts/doctor.sh` to check API, worker and beat health, the queue and free space. The release includes Prometheus rules in `deploy/prometheus` and a Grafana dashboard in `deploy/grafana/erivo.json`. Set the scrape target to a private API address and store the metrics token in the configured credentials file. The default rules warn when the queue stays at or above 80% capacity for two minutes.

A successful SDK response can arrive before processing finishes. If the oldest entry keeps aging, check worker logs and database health. Inspect failed entries with `docker compose exec -T worker python -m erivo.domains.ingest.recovery list`. Follow the [queue recovery steps](troubleshooting.md#queue-keeps-growing) before retrying.

Replay and profile records follow project retention by default. Set `REPLAY_RETENTION_DAYS` or `PROFILE_RETENTION_DAYS` to a positive integer in the deployment environment to cap their lifetime. The shorter of each cap and the project period applies to existing data at the next cleanup.

## Backups and recovery

!!! warning "The backup stops writes"
    The bundled backup and upgrade scripts require local file storage and separate API, worker and beat containers. They stop these services and Valkey during the snapshot. For S3, arrange a coordinated backup of the bucket, queue and database with your operator.

Schedule a maintenance window. Use an absolute path on protected storage. Keep the matching deployment bundle and image. Encrypt the backup before copying it off-site. Back up external object storage separately.

```bash
./deploy/scripts/backup.sh /srv/backups/erivo-first
```

On an isolated replacement host, unpack the matching release into a fresh directory with unused volumes. Block outbound notifications while testing.

```bash
./deploy/scripts/restore.sh /srv/backups/erivo-first
./deploy/scripts/doctor.sh
```

Verify sign-in, historical issue counts, attachments, channel settings and new ingestion. Record downtime and the timestamp of the last recovered event. Only then change DNS.

## Upgrade and rollback

Review release notes and test against a restored copy. Replace the sample version with a published compatible tag. Use a new backup path.

```bash
./deploy/scripts/upgrade.sh 1.2.3 /srv/backups/erivo-before-upgrade
```

If migrations fail, stop writes and preserve diagnostics. Restore the previous deployment and pre-upgrade backup to a clean stack. Starting an older image on a newer schema can corrupt data. Reconcile any events written since the snapshot.
