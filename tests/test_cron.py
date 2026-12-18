import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson
import pytest
import sentry_sdk
from pydantic import ValidationError
from sentry_sdk.crons import capture_checkin
from sentry_sdk.transport import Transport
from sqlalchemy import select

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.channels import format_telegram_alert
from erivo.domains.alerts.models import AlertDelivery, AlertRule, NotificationOutbox
from erivo.domains.alerts.schemas import RuleIn
from erivo.domains.cron import service as cron_module
from erivo.domains.cron.models import CronMonitor, CronRun
from erivo.domains.cron.schedule import CronConfig
from erivo.domains.cron.schemas import CronMonitorIn
from erivo.domains.cron.service import CronService
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.ingest.envelope import parse_envelope
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project

NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)
CONFIG = {"schedule": {"type": "interval", "value": 5, "unit": "minute"}, "max_runtime": 2}
USER = AuthenticatedUser(1, "admin@example.com", True, 1, ["*"])


@pytest.fixture
async def cron_app(tmp_path, monkeypatch):
    from erivo.domains.pipeline.service import IngestPipelineService

    class Clock(datetime):
        current = NOW

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(cron_module, "datetime", Clock)
    settings = Settings(LITE_DATA_DIR=tmp_path)
    db = Database(settings)
    redis = create_valkey(settings.VALKEY_URL)
    try:
        await db.create_schema()
        async with db.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                Project(id=i, organization_id=1, name=slug, slug=slug)
                for i, slug in [(1, "app"), (2, "other")]
            )
            await session.flush()
            session.add_all(
                AlertRule(
                    id=i,
                    project_id=project,
                    name="Runs",
                    kind=kind,
                    is_active=active,
                    actions=[{"type": "email", "to": "alerts@example.com"}],
                )
                for i, project, kind, active in [
                    (1, 1, "cron", True),
                    (2, 1, "cron", False),
                    (3, 1, "uptime", True),
                    (4, 2, "cron", True),
                ]
            )
        storage = LocalStorage(str(tmp_path))
        buffer = ValkeyStreamBuffer(redis, "cron-tests", 20)
        pipeline = IngestPipelineService(
            db, buffer, storage, Symbolicator(db, storage, settings), redis, settings
        )
        yield db, CronService(db), pipeline, Clock
    finally:
        await redis.aclose()
        await db.dispose()


def check(minutes, status, check_id=None, *, env="production", project=1, **fields):
    check_id = check_id or uuid4()
    delivery = uuid4().hex
    return Entry(
        project,
        "check_in",
        delivery,
        int((NOW + timedelta(minutes=minutes)).timestamp() * 1000),
        "",
        orjson.dumps(
            {
                "check_in_id": check_id.hex,
                "monitor_slug": "job",
                "status": status,
                "environment": env,
                **fields,
            }
        ),
        stream_id=delivery,
    )


async def test_sdk_schedule_timeouts_misses_recovery_and_dedup(cron_app):
    db, service, pipeline, clock = cron_app
    check_id = uuid4()
    start = check(5, "in_progress", check_id)
    await pipeline.persist_batch([check(0, "ok", monitor_config=CONFIG), start, start])
    [monitor] = await service.list(USER, "example", "app")
    assert monitor.config_source == "sdk"
    assert monitor.next_check_in_at == NOW + timedelta(minutes=10)
    clock.current = NOW + timedelta(minutes=7)
    await asyncio.gather(service.check_due(), service.check_due())
    await pipeline.persist_batch([check(8, "ok", check_id, duration=180)])
    clock.current = NOW + timedelta(minutes=11)
    await service.check_due()
    await service.check_due()
    await pipeline.persist_batch([check(15, "ok"), check(15.1, "ok")])
    result = await service.get(USER, "example", "app", monitor.id)
    assert result.status == "ok"
    assert result.next_check_in_at == NOW + timedelta(minutes=20)
    history = await service.history(USER, "example", "app", monitor.id, 500, None)
    assert [row.status for row in history] == ["ok", "ok", "missed", "timeout", "ok"]
    assert history[2].expected_at == NOW + timedelta(minutes=10)
    assert history[3].check_in_id == check_id
    assert history[3].finished_at == NOW + timedelta(minutes=7)
    page = await service.history(USER, "example", "app", monitor.id, 2, history[1].id)
    assert page == history[2:4]
    async with db.session() as session:
        deliveries = (await session.scalars(select(AlertDelivery).order_by(AlertDelivery.id))).all()
        outbox = (await session.scalars(select(NotificationOutbox))).all()
    assert [
        (row.rule_id, row.payload["status"], row.payload["check_in_status"]) for row in deliveries
    ] == [(1, "failed", "timeout"), (1, "recovered", "ok")]
    assert len(outbox) == 2 and all(row.kind == "cron" and row.processed_at for row in outbox)
    message = format_telegram_alert(
        {**deliveries[0].payload, "organization_slug": "example", "project_slug": "app"},
        "https://erivo.example",
    )
    assert message["reply_markup"]["inline_keyboard"][0][0]["url"].endswith(
        f"/p/app/cron?monitor={monitor.id}"
    )


async def test_sdk_isolation_thresholds_and_stale_results(cron_app):
    db, service, pipeline, _ = cron_app
    config = {**CONFIG, "failure_issue_threshold": 2, "recovery_threshold": 2}
    check_id = uuid4()
    pending = uuid4()
    await pipeline.persist_batch(
        [
            check(0, "ok", monitor_config=config),
            check(0.1, "in_progress", pending),
            check(1, "error", check_id),
            check(1, "ok", check_id, env="staging"),
            check(1, "ok", check_id, project=2),
            check(2, "error"),
            check(2.1, "ok", pending),
            check(3, "ok", monitor_config={"schedule": "bad"}),
        ]
    )
    [production, staging] = await service.list(USER, "example", "app")
    assert production.status == "error" and production.config == CronConfig.model_validate(config)
    assert staging.status == "ok"
    await pipeline.persist_batch([check(4, "ok")])
    assert (await service.get(USER, "example", "app", production.id)).status == "ok"
    async with db.session() as session:
        deliveries = (await session.scalars(select(AlertDelivery).order_by(AlertDelivery.id))).all()
        same_id = (
            await session.scalars(select(CronRun).where(CronRun.check_in_id == check_id))
        ).all()
    assert {row.status for row in same_id} == {"ok", "error"} and len(same_id) == 3
    assert [row.payload["status"] for row in deliveries] == ["failed", "recovered"]


async def test_management_access_and_paused_monitor(cron_app):
    db, service, pipeline, clock = cron_app
    body = CronMonitorIn(slug="job", name="Jobs", config=CONFIG)
    monitor = await service.create(USER, "example", "app", body)
    with pytest.raises(DomainError) as error:
        await service.get(USER, "example", "other", monitor.id)
    assert error.value.status == 404
    outsider = AuthenticatedUser(2, "outsider@example.com", False, 2, ["*"])
    with pytest.raises(DomainError) as error:
        await service.update(outsider, "example", "app", monitor.id, body)
    assert error.value.status in (403, 404)
    paused = await service.update(
        USER, "example", "app", monitor.id, body.model_copy(update={"is_active": False})
    )
    assert paused.next_check_in_at is None
    await pipeline.persist_batch([check(10, "error", monitor_config={**CONFIG, "max_runtime": 9})])
    clock.current = NOW + timedelta(minutes=20)
    await service.check_due()
    updated = await service.get(USER, "example", "app", monitor.id)
    assert updated.config == body.config and updated.status == "unknown"
    assert updated.config_source == "manual" and updated.next_check_in_at is None
    [result] = await service.history(USER, "example", "app", monitor.id, 100, None)
    assert result.status == "error"
    await service.delete(USER, "example", "app", monitor.id)
    async with db.session() as session:
        assert await session.scalar(select(CronMonitor)) is None
        assert await session.scalar(select(CronRun)) is None
        assert await session.scalar(select(NotificationOutbox)) is None


async def test_real_sdk_envelope_creates_monitor_and_finishes_run(cron_app):
    _, service, pipeline, _ = cron_app
    deliveries = []

    class CaptureTransport(Transport):
        def capture_envelope(self, envelope):
            deliveries.append(envelope.serialize())

    with (
        sentry_sdk.isolation_scope() as scope,
        sentry_sdk.Client(
            transport=CaptureTransport(), environment="staging", default_integrations=False
        ) as sdk,
    ):
        scope.set_client(sdk)
        check_id = capture_checkin("cleanup", status="in_progress", monitor_config=CONFIG)
        capture_checkin("cleanup", check_in_id=check_id, status="ok", duration=1.25)
        sdk.flush()

    entries = []
    for i, raw in enumerate(deliveries):
        envelope = parse_envelope(raw, 1024**2, 20 * 1024**2)
        entries.extend(
            Entry(
                1,
                item.type,
                envelope.event_id,
                int(NOW.timestamp() * 1000),
                "",
                bytes(item.payload),
                stream_id=f"{i + 1}-0",
            )
            for item in envelope.items
            if item.type == "check_in"
        )
    assert len(entries) == 2
    await pipeline.persist_batch(entries)
    [monitor] = await service.list(USER, "example", "app")
    assert monitor.slug == "cleanup" and monitor.environment == "staging"
    assert monitor.config == CronConfig.model_validate(CONFIG)
    [run] = await service.history(USER, "example", "app", monitor.id, 100, None)
    assert run.status == "ok" and run.duration_ms == 1250


def test_calendar_crontab_and_validation():
    feb = datetime(2026, 2, 1, 12, tzinfo=UTC)
    month = CronConfig(schedule={"type": "interval", "value": 1, "unit": "month"})
    assert month.next_after(feb.replace(month=1, day=31), feb) == feb.replace(month=3, day=31)
    config = CronConfig(
        schedule={"type": "crontab", "value": "0 9 * * *"}, timezone="Europe/Berlin"
    )
    before_dst = datetime(2026, 3, 28, 8, tzinfo=UTC)
    assert config.next_after(before_dst, before_dst) == datetime(2026, 3, 29, 7, tzinfo=UTC)
    with pytest.raises(ValidationError):
        CronConfig(schedule={"type": "crontab", "value": "* * * * * *"})
    with pytest.raises(ValidationError):
        RuleIn(
            name="Cron",
            kind="cron",
            filters={"environment": "production"},
            actions=[{"type": "email"}],
        )
