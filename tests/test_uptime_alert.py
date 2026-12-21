import asyncio
import hmac
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import orjson
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from erivo.api.errors import DomainError
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts.channels import format_alert
from erivo.domains.alerts.models import AlertDelivery, AlertRule, NotificationOutbox
from erivo.domains.alerts.repository import AlertRepository
from erivo.domains.alerts.schemas import RuleIn
from erivo.domains.alerts.service import AlertService, rule_values
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.models import Organization
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import CheckIn, UptimeCheckDetails, UptimeMonitor
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.schemas import UptimeMonitorIn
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
            {"type": "webhook", "url": "https://receiver.example/hook", "secret": "test-key"},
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
        if request.url.host != "receiver.example":
            assert "Idempotency-Key" not in request.headers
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


async def test_webhook_retry_after_lost_response_reuses_key_and_signed_body(setup):
    database, settings, secrets = setup
    for monitor_id in (1, 2):
        await record_failure(database, await load_monitor(database, monitor_id))
    async with database.session() as session:
        first, second = await session.scalars(
            select(AlertDelivery.id)
            .where(AlertDelivery.action_index == 0)
            .order_by(AlertDelivery.id)
        )

    requests = []

    def handle(request):
        requests.append(request)
        if len(requests) == 1:
            raise httpx.ReadTimeout("response lost after receiver accepted the webhook")
        return httpx.Response(200)

    async with (
        create_valkey("") as redis,
        httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client,
    ):
        alerts = AlertService(database, redis, settings, client, secrets)
        with pytest.raises(httpx.ReadTimeout):
            await alerts.deliver(first)
        await alerts.deliver(first)
        await alerts.deliver(first)  # Already sent, even if a duplicate task runs.
        await alerts.deliver(second)

    initial, retry, other = requests
    key = initial.headers["Idempotency-Key"]
    assert key and retry.headers["Idempotency-Key"] == key
    assert other.headers["Idempotency-Key"] != key
    assert initial.content == retry.content
    assert key.encode() not in retry.content
    signature = hmac.digest(b"test-key", retry.content, "sha256").hex()
    assert retry.headers["X-Erivo-Signature"] == f"sha256={signature}"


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


ADMIN = AuthenticatedUser(1, "admin@example.test", True, 1, ["*"])


async def test_uptime_confirmation_history_and_sanitized_reasons(setup):
    database, settings, _ = setup
    responses = iter([503, 204, 503, 503, httpx.PoolTimeout("private-value"), 204])

    def handle(request):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return httpx.Response(response, headers={"x-secret": "private-value"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        uptime = UptimeService(database, client, settings)
        body = UptimeMonitorIn(
            name="probe", slug="probe", url=TARGET_URL, expected_statuses=[204, 201]
        )
        created = await uptime.create(ADMIN, "example", "app", body)
        assert created.expected_statuses == [201, 204]
        legacy = UptimeMonitorIn(name="probe edited", slug="probe", url=TARGET_URL)
        edited = await uptime.update(ADMIN, "example", "app", created.id, legacy)
        assert edited.expected_statuses == [201, 204]
        now = datetime.now(UTC) - timedelta(minutes=5)
        async with database.transaction() as session:
            session.add(
                CheckIn(
                    id=uuid4(),
                    project_id=1,
                    monitor_slug="probe",
                    timestamp=now,
                    status="error",
                    payload={"url": TARGET_URL, "uptime_monitor_id": created.id},
                )
            )
        for minute, status in enumerate(["ok", "error", "error", "ok"]):
            async with database.session() as session:
                rows = await TelemetryRepository(session).uptime_monitors(1)
                monitor, options = next(pair for pair in rows if pair[0].id == created.id)
            await uptime._check(monitor, now + timedelta(minutes=minute), options)
            assert (await load_monitor(database, created.id)).last_status == status

        history = await uptime.history(ADMIN, "example", "app", created.id, "24h", 3)
        assert history.region is None
        assert history.checks[0].timestamp.tzinfo is UTC
        assert (history.total_checks, history.successful_checks, history.failed_checks) == (4, 2, 1)
        assert history.unknown_checks == 1
        assert history.availability_percent == pytest.approx(200 / 3)
        assert history.average_latency_ms is not None
        assert [(r.status, r.reason, r.http_status, r.attempts) for r in history.checks] == [
            ("ok", None, 204, 1),
            ("unknown", "checker_unavailable", None, 1),
            ("error", "unexpected_status", 503, 2),
        ]
        assert "private-value" not in history.model_dump_json()
        with pytest.raises(DomainError) as exc:
            await uptime.history(ADMIN, "example", "other", created.id, "24h", 10)
        assert exc.value.status == 404
        cleared = await uptime.update(
            ADMIN,
            "example",
            "app",
            created.id,
            UptimeMonitorIn(name="probe", slug="probe", url=TARGET_URL, expected_statuses=None),
        )
        assert cleared.expected_statuses is None

    async with database.session() as session:
        assert len((await session.scalars(select(NotificationOutbox))).all()) == 2
        assert len((await session.scalars(select(UptimeCheckDetails))).all()) == 4
        payloads = (await session.scalars(select(CheckIn.payload))).all()
        assert sum(payload == {} for payload in payloads) == 4
        legacy_view = await TelemetryRepository(session).check_ins(
            1, 10, "probe", 1, "uptime", project_ids=select(Project.id).where(Project.id == 1)
        )
        assert len(legacy_view) == 5


async def test_uptime_latency_and_hard_timeout_do_not_read_body(setup):
    database, settings, _ = setup
    monitor = await load_monitor(database)
    monitor.timeout_seconds = 1
    header_delay = 0.02

    class UnreadableBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            pytest.fail("uptime should not read the response body")
            yield b""

    async def handle(request):
        await asyncio.sleep(header_delay)
        return httpx.Response(200, stream=UnreadableBody())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        uptime = UptimeService(database, client, settings)
        slow = await uptime._probe(monitor, [200], 1)
        assert (slow.reason, slow.http_status) == ("latency_exceeded", 200)
        assert slow.duration_ms >= 20
        header_delay = 10
        timed_out = await uptime._probe(monitor, [200], None)
        assert (timed_out.status, timed_out.reason) == ("error", "timeout")
        assert 900 <= timed_out.duration_ms < 2_000


async def test_uptime_discards_result_after_options_change(setup):
    database, settings, _ = setup
    snapshot = await load_monitor(database)
    body = UptimeMonitorIn(name="api", slug="api", url=TARGET_URL, max_latency_ms=50)

    async def handle(request):
        await uptime.update(ADMIN, "example", "app", snapshot.id, body)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        uptime = UptimeService(database, client, settings)
        await uptime._check(snapshot, NOW)
        assert (await load_monitor(database)).last_checked_at is None
        history = await uptime.history(ADMIN, "example", "app", snapshot.id, "30d", 10)
        assert history.total_checks == 0
        assert history.availability_percent is None and history.average_latency_ms is None


@pytest.mark.parametrize(
    "options",
    [
        {"expected_statuses": []},
        {"expected_statuses": [200, 200]},
        {"expected_status": 600},
        {"timeout_seconds": 121},
        {"max_latency_ms": 0},
    ],
)
def test_uptime_rejects_invalid_probe_settings(options):
    with pytest.raises(ValidationError):
        UptimeMonitorIn(name="probe", slug="probe", url=TARGET_URL, **options)
