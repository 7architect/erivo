# Investigate an error

## Triage

In Issues, filter by `is:unresolved environment:production`. Inspect the latest stack, compare events, then review breadcrumbs and attachments. Use the trace ID to find related requests and logs. A missing event body can indicate sampling. The issue counter includes repeated events.

## Verify a fix

Assign an owner, ship a release with a unique version and resolve the issue. Create a regression rule in Project alerts, test the channel, and review delivery history. If the problem recurs, compare versions and environments before changing the grouping.

## Account protection

Enable an authenticator under Account. Save the setup key privately. Signing out everywhere ends browser sessions. Revoke API tokens separately.
