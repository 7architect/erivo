from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select, update
from test_filtered_alerts import alerts_setup as alerts_setup
from test_filtered_alerts import database_url as database_url
from test_filtered_alerts import delivered, entry, rule

from erivo.core.sql import is_sqlite
from erivo.domains.alerts.filters import EventFilters
from erivo.domains.alerts.models import NotificationOutbox, NotificationTrigger
from erivo.domains.alerts.repository import AlertRepository
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueTagValue
from erivo.domains.issues.search import compile_terms, parse
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import ProjectRepository


@pytest.mark.parametrize("scrub", [{"deny_keys": ["private"]}, {"ip": True}, {"email": True}])
async def test_scrub_edit_disables_legacy_fallback_and_invalidates_pending_trigger(
    alerts_setup, scrub
):
    database, pipeline, alerts, _ = alerts_setup
    now = datetime.now(UTC) - timedelta(seconds=1)
    filters = {"tags": {"private": "old"}, "environment": "private-env"}
    async with database.transaction() as session:
        session.add(
            Project(
                id=2,
                organization_id=1,
                name="Control",
                slug="control",
                settings={"scrub": {"ip": False, "email": False, "deny_keys": []}},
            )
        )
        session.add_all(
            [rule("filtered", "new_issue", filters), rule("unfiltered", "new_issue", {})]
        )

    legacy = entry(now, "legacy", **filters, release="private-release")
    control = replace(entry(now, "control", **filters), project_id=2)
    await pipeline.persist_batch(
        [legacy, control, entry(now, "main", **filters), entry(now, "main", **filters)]
    )
    async with database.transaction() as session:
        # Simulate payloads and aggregates committed before the occurrences migration.
        await session.execute(
            delete(IssueOccurrence).where(
                IssueOccurrence.event_id.in_([UUID(legacy.event_id), UUID(control.event_id)])
            )
        )
        pending = await AlertRepository(session).pending_outbox()
        assert len(pending) == 3
        assert all(event.tags and event.tags["private"] == "old" for event in pending)

    async with database.transaction() as session:
        await ProjectRepository(session).update(
            1,
            name=None,
            platform=None,
            settings={"scrub": scrub},
            is_active=None,
            retention_days=None,
        )

    async with database.session() as session:
        for query in ("private:old", "environment:private-env"):
            matches = compile_terms(parse(query), 1, sqlite=is_sqlite(session))
            assert list(await session.scalars(select(Issue.project_id).where(matches))) == [2]
        assert (
            await session.scalar(
                select(IssueTagValue.value).join(Issue).where(Issue.project_id == 1)
            )
            is None
        )
        repository = AlertRepository(session)
        pending = await repository.pending_outbox()
        assert len(pending) == 3
        assert all((event.tags is None) == (event.project_id == 1) for event in pending)
        since, until = now - timedelta(seconds=1), now + timedelta(seconds=1)
        for predicate in (filters, {"tags": filters["tags"]}, {"environment": "private-env"}):
            parsed = EventFilters.parse(predicate)
            frequency = rule("check", "event_frequency", {**predicate, "scope": "project"})
            assert await repository.frequency_targets(frequency, parsed, since, until) == []
            frequency.project_id = 2
            assert await repository.frequency_targets(frequency, parsed, since, until) == [None]
        frequency = rule("check", "event_frequency", {"scope": "project"}, threshold=2)
        parsed = EventFilters.parse(frequency.filters)
        assert await repository.frequency_targets(frequency, parsed, since, until) == [None]
        frequency.threshold = 3  # No fallback to the third, legacy event.
        assert await repository.frequency_targets(frequency, parsed, since, until) == []

    await alerts.dispatch_outbox()
    assert set(await delivered(database)) == {"unfiltered"}


async def test_trigger_retention_and_processed_outbox_cleanup(alerts_setup):
    database, pipeline, alerts, _ = alerts_setup
    now = datetime.now(UTC)
    async with database.transaction() as session:
        project = await session.get_one(Project, 1)
        project.retention_days = 1
        session.add(Project(id=2, organization_id=1, name="Control", slug="control"))
        session.add(rule("filtered", "new_issue", {"tags": {"private": "old"}}))
    control = replace(entry(now, "control", tags={"private": "old"}), project_id=2)
    await pipeline.persist_batch(
        [
            entry(now, "expired", tags={"private": "old"}),
            entry(now, "fresh", tags={"private": "old"}),
            control,
        ]
    )
    async with database.transaction() as session:
        control_id, expired_id, fresh_id = await session.scalars(
            select(NotificationOutbox.id).join(Issue).order_by(Issue.title)
        )
        # Outbox retention tracks when the trigger snapshot was added, not event time.
        await session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id.in_([expired_id, control_id]))
            .values(created_at=now - timedelta(days=2))
        )
    await PartitionManager(database, alerts._settings).cleanup()
    async with database.session() as session:
        assert set(await session.scalars(select(NotificationOutbox.id))) == {
            expired_id,
            fresh_id,
            control_id,
        }
        assert set(await session.scalars(select(NotificationTrigger.outbox_id))) == {
            fresh_id,
            control_id,
        }

    await alerts.dispatch_outbox()
    deliveries = await delivered(database)
    assert set(deliveries) == {"filtered"}
    assert deliveries["filtered"][1]["id"] == fresh_id
    async with database.session() as session:
        assert set(
            await session.scalars(
                select(NotificationOutbox.id).where(NotificationOutbox.processed_at.is_not(None))
            )
        ) == {expired_id, fresh_id, control_id}
        assert list(await session.scalars(select(NotificationTrigger.outbox_id))) == []
