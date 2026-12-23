# Read issues through the API

Use the management API to build a report or connect an internal tool. The example uses curl, an organization with at least one project and a read-only token.

## Create a token

Open **Account → API tokens**. Create a token with a short expiration. Select only the scopes required by your integration.

| Request | Scope |
| --- | --- |
| List organizations | `org:read` |
| List projects | `project:read` |
| Read issues and events | `event:read` |

Store the token as `ERIVO_TOKEN` in your shell's secret environment. The project DSN is only for SDK submissions.

## Find the organization slug

```bash
ERIVO_URL=http://localhost:8000
curl -fsS -H "Authorization: Bearer $ERIVO_TOKEN" \
  "$ERIVO_URL/api/0/organizations/"
```

Read the `slug` field in the JSON array. Replace `shop` below with your own slug.

```bash
ORG=shop
curl -fsS -H "Authorization: Bearer $ERIVO_TOKEN" \
  "$ERIVO_URL/api/0/organizations/$ORG/projects/"
```

## Find the most frequent errors

```bash
curl -fsS -G -H "Authorization: Bearer $ERIVO_TOKEN" \
  --data-urlencode 'query=is:unresolved' --data 'sort=freq' --data 'limit=10' \
  "$ERIVO_URL/api/0/organizations/$ORG/issues/"
```

Read `title`, `count` and `lastSeen`. An empty array means no visible issues match the query. Use `query=` to include all statuses. For pagination inspect the `Link` header with `curl -i` and follow the next cursor while results remain. Send your bearer token only to your Erivo origin.

On HTTP 401, check token expiry. On 403, check the token scopes and account permissions. Revoke the token when you retire the integration.

[OpenAPI schema](https://github.com/yaroslavlky/erivo/blob/main/frontend/openapi.json) · [MCP configuration](https://github.com/yaroslavlky/erivo/blob/main/docs/architecture.md#mcp)
