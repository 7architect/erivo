# Configuration

For Pro, edit the private `.env` beside `compose.yaml`. Check the [service environment](https://github.com/yaroslavlky/erivo/blob/main/compose.yaml) before adding a setting. Compose forwards only the variables defined for each service. Recreate affected containers and run the [deployment checks](production.md).

## Server and access

| Setting | What to set |
| --- | --- |
| `PUBLIC_URL` | External origin used in links and DSNs, such as `https://errors.example.org`. Production requires HTTPS and no path prefix. |
| `SECRET_KEY` | Keep the generated encryption key stable and back it up with the database. Losing it can make stored credentials unreadable. |
| `FRONTEND_ORIGINS` | JSON list of trusted browser UI origins. Avoid wildcards. |
| `EMAIL_URL` | SMTP connection for invitations and password resets. Test with a mailbox you control. |
| `METRICS_TOKEN` | Private bearer token for `/metrics`. Store it separately from project DSNs. |

Keep `ENABLE_USER_REGISTRATION`, `ENABLE_DOCS` and `ALLOW_PRIVATE_WEBHOOKS` disabled on a public server. Review outbound access before enabling integrations.

## Retention and volume

| Setting | Default | Effect |
| --- | --- | --- |
| `EVENT_RETENTION_DAYS` | 90 | Default event lifetime, subject to project settings |
| `ISSUE_RETENTION_DAYS` | 180 | Retention for inactive issues |
| `STORE_PER_ISSUE_HOURLY` | 25 | Full event examples stored per issue per hour. Occurrence counts can keep growing. |
| `REPLAY_RETENTION_DAYS`, `PROFILE_RETENTION_DAYS` | Unset | Optional shorter lifetimes, in whole days, capped by event retention |

!!! warning "Shorter retention affects existing data"
    The next cleanup can remove older data. Test your restore process before reducing retention.

## Request sizes

The default Compose limits are 20 MiB per envelope, 1 MiB per event and 20 MiB per attachment. Check `INGEST_MAX_ENVELOPE_BYTES`, `INGEST_MAX_EVENT_BYTES` and `INGEST_MAX_ATTACHMENT_BYTES` together. A 20 MiB attachment plus envelope headers can exceed the envelope limit. A reverse proxy may impose a smaller cap.

## File storage

For local storage, keep the mounted volume. For S3 configure `FILE_STORAGE=s3`, `S3_BUCKET`, `S3_ENDPOINT`, `S3_ACCESS_KEY` and `S3_SECRET_KEY`. Changing the setting leaves existing files in their old location. Plan a separate transfer, verify reads and writes, and include a synchronized bucket snapshot in recovery drills.

[Full settings reference](https://github.com/yaroslavlky/erivo/blob/main/erivo/core/settings.py)
