import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import orjson
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.channels import format_alert
from erivo.domains.alerts.models import AlertDelivery, AlertRule, NotificationOutbox
from erivo.domains.alerts.repository import AlertRepository
from erivo.domains.alerts.schemas import RuleIn
from erivo.domains.alerts.service import AlertService, rule_values
from erivo.domains.organizations.models import Organization
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import CheckIn, UptimeMonitor
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.uptime import UptimeService

TARGET_URL = "https://monitor.example/probe?key=private-value"
NOW = datetime(2026, 12, 18, tzinfo=UTC)


@pytest.fixture
async def setup(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'uptime.db'}",
        ALLOW_PRIVATE_WEBHOOKS=True,
        PUBLIC_URL="https://erivo.example",
    )
    database = Database(settings)
    secrets = SecretBox(settings.SECRET_KEY)
    rule = RuleIn(
        name="Availability",
        kind="uptime",
        cooldown=86400,
        actions=[
            {"type": "webhook", "url": "https://receiver.example/hook"},
            {"type": "telegram", "token": "test-token", "chat_id": "123"},
        ],
    )
    await database.create_schema()
    try:
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(id=i, organization_id=1, name=slug, slug=slug)
                    for i, slug in [(1, "app"), (2, "other")]
                ]
            )
            await session.flush()
            session.add_all(
                [
                    UptimeMonitor(id=i, project_id=1, slug=slug, name=slug, url=TARGET_URL)
                    for i, slug in [(1, "api"), (2, "website")]
                ]
            )
            for id_, project_id, kind, active in [
                (1, 1, "uptime", True),
                (2, 1, "uptime", False),
                (3, 2, "uptime", True),
                (4, 1, "new_issue", True),
            ]:
                values = rule_values(rule, secrets)
                values.update(kind=kind, is_active=active)
                session.add(AlertRule(id=id_, project_id=project_id, **values))
        yield database, settings, secrets
    finally:
        await database.dispose()


async def load_monitor(database, monitor_id=1):
    async with database.session() as session:
        return await session.get(UptimeMonitor, monitor_id)


async def test_uptime_delivers_only_transitions_for_active_project_rule(setup):
    database, settings, secrets = setup
    webhooks, telegram = [], []
    response_status = 200

    def handle(request):
        if request.url.host == "monitor.example":
            return httpx.Response(response_status)
        target = webhooks if request.url.host == "receiver.example" else telegram
        target.append(orjson.loads(request.content))
        return httpx.Response(200)

    redis = create_valkey("")
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            uptime = UptimeService(database, client, settings)
            alerts = AlertService(database, redis, settings, client, secrets)
            for minute, monitor_id, status_code in [
                (0, 1, 200),
                (1, 1, 503),
                (2, 1, 503),
                (3, 1, 200),
                (4, 1, 200),
                (5, 1, 503),
                (6, 2, 503),
            ]:
                response_status = status_code
                await uptime._check(
                    await load_monitor(database, monitor_id), NOW + timedelta(minutes=minute)
                )
            await alerts.dispatch_outbox()
            await alerts.dispatch_outbox()
    finally:
        await redis.aclose()

    assert [(p["monitor_slug"], p["status"]) for p in webhooks] == [
        ("api", "down"),
        ("api", "recovered"),
        ("api", "down"),
        ("website", "down"),
    ]
    assert len(telegram) == 4
    assert "Uptime recovered" in telegram[1]["text"]
    assert telegram[1]["reply_markup"]["inline_keyboard"][0][0]["url"] == (
        "https://erivo.example/o/example/p/app/uptime?monitor=api"
    )
    assert "Uptime down" in format_alert(webhooks[0])
    assert "Uptime recovered" in format_alert(webhooks[1])
    assert all(p["kind"] == "uptime" and "_channel_id" not in p for p in webhooks)
    assert b"private-value" not in orjson.dumps([webhooks, telegram])
    async with database.session() as session:
        assert len((await session.scalars(select(CheckIn))).all()) == 7
        deliveries = (await session.scalars(select(AlertDelivery))).all()
        assert len(deliveries) == 8
        assert all(row.rule_id == 1 and row.status == "sent" for row in deliveries)


async def record_failure(database, monitor, timestamp=NOW):
    async with database.transaction() as session:
        await TelemetryRepository(session).record_monitor_check(
            monitor,
            CheckIn(
                id=uuid4(),
                project_id=monitor.project_id,
                monitor_slug=monitor.slug,
                status="error",
                timestamp=timestamp,
                payload={"url": TARGET_URL},
            ),
        )


async def test_uptime_duplicate_scheduler_snapshots_only_record_once(setup):
    database, _, _ = setup
    first, duplicate = await load_monitor(database), await load_monitor(database)
    await asyncio.gather(record_failure(database, first), record_failure(database, duplicate))
    await record_failure(database, await load_monitor(database), NOW - timedelta(seconds=1))

    async with database.session() as session:
        assert len((await session.scalars(select(CheckIn))).all()) == 1
        events = (await session.scalars(select(NotificationOutbox))).all()
        assert len(events) == 1 and events[0].processed_at is not None
        assert len((await session.scalars(select(AlertDelivery))).all()) == 2


async def test_uptime_rolls_back_check_and_transition_if_queue_write_fails(setup, monkeypatch):
    database, _, _ = setup
    insert_delivery = AlertRepository.insert_delivery

    async def fail_after_insert(self, *args):
        await insert_delivery(self, *args)
        raise RuntimeError("delivery write failed")

    monkeypatch.setattr(AlertRepository, "insert_delivery", fail_after_insert)
    with pytest.raises(RuntimeError, match="delivery write failed"):
        await record_failure(database, await load_monitor(database))
    monitor = await load_monitor(database)
    assert monitor.last_status is None and monitor.last_checked_at is None
    async with database.session() as session:
        assert await session.scalar(select(CheckIn)) is None
        assert await session.scalar(select(NotificationOutbox)) is None
        assert await session.scalar(select(AlertDelivery)) is None


def test_uptime_rules_do_not_accept_monitor_filters():
    with pytest.raises(ValidationError, match="do not support filters"):
        RuleIn.model_validate(
            {
                "name": "Availability",
                "kind": "uptime",
                "filters": {"monitor": "api"},
                "actions": [{"type": "email", "to": "oncall@example.com"}],
            }
        )
