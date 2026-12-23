# Release notes

Use [GitHub Releases](https://github.com/yaroslavlky/erivo/releases) to find a specific version, image and available deployment assets. This page describes the current source tree. Check your tag before relying on a feature.

## Interface changes

- The [issue list](features.md) shows priority, hourly activity and the assignee next to each error. Returning from an issue restores the previous list context.
- Issue details open on the stack trace. A newer event can arrive without replacing the event under investigation.
- Overview shows recent unresolved issues first. The log explorer lets you filter by trace ID independently of message text.

## Upgrade checklist

1. Check [retention settings](configuration.md) before the next cleanup.
2. Use `create-admin` for administrators. The `create-user` command creates ordinary accounts.
3. Keep the demo profile separate from production data.
4. Test [backup and recovery](production.md) with the matching release before applying migrations.
