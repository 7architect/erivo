# Is Erivo a fit?

Start with the failure you need to investigate and the people who will operate the service. Run a small pilot with the actual SDK versions and network paths in your application.

| If you need… | Try | Verify before committing |
| --- | --- | --- |
| Local debugging on a laptop | Lite | Can you tolerate losing pending events on restart? |
| A shared issue inbox on your infrastructure | Pro | Can the team restore PostgreSQL, Valkey and files together? |
| Continuity through host failures | [Multi-node profile](https://github.com/yaroslavlky/erivo/tree/main/deploy/ha) | Who handles failover for each dependency? |
| A managed operations team | Compare hosted services | Who owns upgrades, monitoring and incident response? |

## Coming from Sentry

Erivo accepts events from supported Sentry SDKs. Validate each feature you rely on. A successful error report confirms only that delivery path.

1. Capture an exception in a staging build. Check the original line, release, environment and privacy filters.
2. Trigger a cross-service failure. Open the trace, related logs and any required attachments or replay.
3. Exercise an alert and confirm both delivery and resolution. Test login and project access for a regular team member.
4. Review [identity provider compatibility](https://github.com/yaroslavlky/erivo/blob/main/docs/sso.md) and [what the migration tool copies](migration.md).

## Compare costs

Include storage growth, backups, engineering time and recovery time. Use [measurements from your workload](benchmarks.md) to estimate the capacity you need.
