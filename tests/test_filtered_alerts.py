from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import orjson
import pytest
from sqlalchemy import delete, select, text

from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.models import AlertDelivery, AlertRule, NotificationOutbox
from erivo.domains.alerts.service import AlertService
from erivo.domains.events.models import Event
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import Transaction


@pytest.fixture(scope="module", params=["lite", pytest.param("pro", marks=pytest.mark.integration)])
def database_url(request):
    if request.param == "lite":
        yield "sqlite+aiosqlite:///:memory:"
        return
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
async def alerts_setup(tmp_path, monkeypatch, database_url):
    settings = Settings(DATABASE_URL=database_url, VALKEY_URL="")
    database = Database(settings)
    redis = create_valkey("")
    try:
        if database_url.startswith("postgresql"):
            async with database.transaction() as session:
                await session.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await database.create_schema()
        await PartitionManager(database, settings).maintain()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add(
                Project(
                    id=1,
                    organization_id=1,
                    name="App",
                    slug="app",
                    settings={"store_per_issue_hourly": 0},
                )
            )
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            database,
            ValkeyStreamBuffer(redis, "test", 20),
            storage,
            Symbolicator(database, storage, settings),
            redis,
            settings,
        )
        async with httpx.AsyncClient() as client:
            alerts = AlertService(database, redis, settings, client, SecretBox(settings.SECRET_KEY))
            send = AsyncMock()
            monkeypatch.setattr(alerts, "_send", send)
            yield database, pipeline, alerts, send
        async with database.transaction() as session:
            await session.execute(delete(Organization).where(Organization.id == 1))
    finally:
        await redis.aclose()
        await database.dispose()


def entry(now, group, **fields):
    return Entry(
        1,
        "event",
        uuid4().hex,
        int(now.timestamp() * 1000),
        "",
        orjson.dumps({"message": group, "fingerprint": [group], **fields}),
    )


def rule(name, kind, filters, threshold=1):
    return AlertRule(
        name=name,
        project_id=1,
        kind=kind,
        filters=filters,
        threshold=threshold,
        window_minutes=5,
        actions=[{"type": "email", "to": "oncall@example.org"}],
    )


async def delivered(database):
    async with database.session() as session:
        rows = await session.execute(
            select(AlertRule.name, AlertDelivery.status, AlertDelivery.payload).join(AlertDelivery)
        )
        return {name: (status, payload) for name, status, payload in rows}


async def test_frequency_counts_matching_received_events_once_for_each_scope(alerts_setup):
    database, pipeline, alerts, send = alerts_setup
    now = datetime.now(UTC) - timedelta(seconds=1)
    matching = {"environment": "prod", "tags": {"region": "eu", "tier": "api"}}
    legacy = entry(now, "legacy", **matching)
    legacy_other = entry(now, "legacy-other", environment="staging", tags=matching["tags"])
    first = entry(now, "main", **matching, timestamp=(now - timedelta(days=1)).timestamp())
    sampled_out = entry(now, "main", **matching)
    await pipeline.persist_batch(
        [
            legacy,
            legacy_other,
            first,
            sampled_out,
            entry(now, "main", environment="prod", tags={"region": "eu"}),
            entry(now, "main", environment="prod", tags={"tier": "api"}),
            entry(now, "main", environment="staging", tags=matching["tags"]),
            entry(now, "main", tags={**matching["tags"], "environment": "prod"}),
            entry(now, "main", **matching, level="info"),
            entry(now - timedelta(minutes=6), "main", **matching, timestamp=now.timestamp()),
        ]
    )
    await pipeline.persist_batch([sampled_out, first])

    filters = {**matching, "level": "error"}
    async with database.transaction() as session:
        assert (
            await session.scalar(
                select(Event.event_id).where(Event.event_id == UUID(sampled_out.event_id))
            )
            is None
        )
        await session.execute(
            delete(IssueOccurrence).where(
                IssueOccurrence.event_id.in_([UUID(legacy.event_id), UUID(legacy_other.event_id)])
            )
        )
        session.add_all(
            [
                rule("issue yes", "event_frequency", filters, 2),
                rule("issue no", "event_frequency", filters, 3),
                rule("project yes", "event_frequency", {**filters, "scope": "project"}, 3),
                rule("project no", "event_frequency", {**filters, "scope": "project"}, 4),
                rule("project all", "event_frequency", {"scope": "project"}, 9),
                rule("project all below", "event_frequency", {"scope": "project"}, 10),
            ]
        )

    await alerts.check_frequency()
    await alerts.dispatch_outbox()
    await alerts.check_frequency()
    await alerts.dispatch_outbox()
    rows = await delivered(database)
    assert set(rows) == {"issue yes", "project yes", "project all"}
    assert rows["issue yes"][0] == rows["project yes"][0] == "sent"
    assert rows["issue yes"][1]["issue_id"] is not None
    assert rows["project yes"][1]["issue_id"] is None
    assert send.await_count == 3


async def test_frequency_matches_quoted_tag_key_literally(alerts_setup):
    database, pipeline, alerts, _ = alerts_setup
    now = datetime.now(UTC) - timedelta(seconds=1)
    key = 'a"b'
    await pipeline.persist_batch(
        [entry(now, "one", tags={key: "other"}), entry(now, "one", tags={key: "ok"})]
    )
    async with database.transaction() as session:
        session.add_all(
            [
                rule("exact", "event_frequency", {"tags": {key: "ok"}}),
                rule("wildcard", "event_frequency", {"tags": {key: "o*"}}),
                rule("different key", "event_frequency", {"tags": {"ab": "ok"}}),
            ]
        )

    await alerts.check_frequency()
    await alerts.dispatch_outbox()
    assert set(await delivered(database)) == {"exact"}


async def test_new_and_regression_match_only_the_events_that_changed_state(alerts_setup):
    database, pipeline, alerts, send = alerts_setup
    now = datetime.now(UTC) - timedelta(seconds=1)
    staging = {"environment": "staging", "tags": {"region": "eu"}, "level": "warning"}
    prod = {"environment": "prod", "tags": {"region": "us"}, "level": "error"}
    await pipeline.persist_batch(
        [entry(now, "one", **staging), entry(now + timedelta(milliseconds=1), "one", **prod)]
    )
    async with database.transaction() as session:
        issue = (await session.scalars(select(Issue))).one()
        issue.status = "resolved"
        session.add_all(
            [
                rule("new yes", "new_issue", staging),
                rule("new later", "new_issue", prod),
                rule("new mixed", "new_issue", {**staging, "tags": prod["tags"]}),
                rule("regression yes", "regression", prod),
                rule("regression later", "regression", staging),
            ]
        )

    trigger = entry(now + timedelta(milliseconds=2), "one", **prod)
    await pipeline.persist_batch(
        [trigger, entry(now + timedelta(milliseconds=3), "one", **staging)]
    )
    await pipeline.persist_batch([trigger])
    async with database.session() as session:
        assert (
            await session.scalar(
                select(Event.event_id).where(Event.event_id == UUID(trigger.event_id))
            )
            is None
        )
    await alerts.dispatch_outbox()
    rows = await delivered(database)
    assert set(rows) == {"new yes", "regression yes"}
    assert rows["new yes"][1]["level"] == "warning"
    assert rows["regression yes"][1]["level"] == "error"
    assert send.await_count == 2


async def test_metric_environment_is_applied_before_aggregation(alerts_setup):
    database, _, alerts, _ = alerts_setup
    now = datetime.now(UTC)
    async with database.transaction() as session:
        for environment, status, duration, tag in (
            ("prod", "ok", 100, "staging"),
            ("staging", "error", 1000, "prod"),
            (None, "error", 1000, "prod"),
        ):
            session.add(
                Transaction(
                    id=uuid4(),
                    project_id=1,
                    name="request",
                    started_at=now,
                    status=status,
                    duration_ms=duration,
                    environment=environment,
                    tags={"environment": tag},
                    payload={},
                )
            )
        session.add_all(
            [
                rule("prod", "metric", {"environment": "prod", "metric": "transactions"}),
                rule(
                    "prod too few", "metric", {"environment": "prod", "metric": "transactions"}, 2
                ),
                rule("prod healthy", "metric", {"environment": "prod", "metric": "error_rate"}),
                rule("staging slow", "metric", {"environment": "staging", "metric": "p95_ms"}, 900),
                rule("missing", "metric", {"environment": "missing", "metric": "transactions"}),
            ]
        )
    await alerts.check_metrics()
    await alerts.dispatch_outbox()
    assert set(await delivered(database)) == {"prod", "staging slow"}


async def test_legacy_outbox_without_trigger_does_not_guess_from_issue(alerts_setup):
    database, pipeline, alerts, _ = alerts_setup
    await pipeline.persist_batch([entry(datetime.now(UTC), "one", environment="prod")])
    async with database.transaction() as session:
        issue_id = await session.scalar(select(Issue.id))
        await session.execute(delete(NotificationOutbox))
        session.add(NotificationOutbox(project_id=1, issue_id=issue_id, kind="new_issue"))
        session.add_all(
            [
                rule("unfiltered", "new_issue", {}),
                rule("filtered", "new_issue", {"environment": "prod"}),
            ]
        )
    await alerts.dispatch_outbox()
    assert set(await delivered(database)) == {"unfiltered"}
