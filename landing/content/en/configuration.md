# Configuration

Keep settings in a private `.env` next to your Compose file. Verify that every changed variable is passed to the intended service in the [Compose definition](https://github.com/yaroslavlky/erivo/blob/main/compose.yaml).

## Access and credentials

| Key | Purpose |
|---|---|
| `PUBLIC_URL` | Public HTTPS origin for DSNs. Use a dedicated hostname. |
| `FRONTEND_ORIGINS` | JSON list of trusted management UI origins. |
| `SECRET_KEY` | Encryption key. Preserve it when restoring channel credentials. |
| `METRICS_TOKEN` | Bearer token for the Prometheus scraper. |
| `EMAIL_URL` | SMTP connection URL. Test delivery and restrict relay permissions. |

Keep `ENABLE_USER_REGISTRATION`, `ENABLE_DOCS` and `ALLOW_PRIVATE_WEBHOOKS` disabled on public servers. Limit outbound traffic and mask personal data at the SDK before transmission.

## Throughput and retention

- `INGEST_MAX_ENVELOPE_BYTES` caps request size. Align proxy limits with your largest legitimate attachment.
- `INGEST_BUFFER_HIGH_WATERMARK` controls queue pressure. Measure worker lag before increasing it.
- `STORE_PER_ISSUE_HOURLY` limits full payloads per issue each hour. Counts can exceed available payloads.
- `EVENT_RETENTION_DAYS` and `ISSUE_RETENTION_DAYS` govern cleanup. Validate deletion on a test project before shortening either window.
- Use `REPLAY_RETENTION_DAYS` and `PROFILE_RETENTION_DAYS` to shorten retention for recordings and profiles. Both settings are optional and cannot extend project retention.

## File storage

Use a persistent volume for local files. For S3, set `FILE_STORAGE=s3`, `S3_BUCKET`, `S3_ENDPOINT` and dedicated access credentials. Test uploads, retrieval, lifecycle and restore before switching. Changing the backend does not migrate existing files.

See [all runtime settings](https://github.com/yaroslavlky/erivo/blob/main/erivo/core/settings.py).
