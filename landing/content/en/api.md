# API reference

## Management

Use a scoped bearer token for JSON requests under `/api/0/`. List organizations with org:read and projects with project:read. The [OpenAPI schema](https://github.com/yaroslavlky/erivo/blob/main/frontend/openapi.json) describes the available endpoints.

## Ingestion

Use the public project DSN in your SDK. A successful response means queued. Inspect Issues and Stats for processing results. Respect Retry-After on 429 or 503.

```bash
curl -fsS -H "Authorization: Bearer $ERIVO_TOKEN" "$ERIVO_URL/api/0/organizations/"
```
