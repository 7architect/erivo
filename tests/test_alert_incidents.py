import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select

from erivo.api.errors import DomainError
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.alerts import service as alert_module
from erivo.domains.alerts.models import AlertDelivery, AlertIncident, AlertIncidentTransition
from erivo.domains.alerts.repository import AlertRepository
from erivo.domains.alerts.schemas import RuleIn
from erivo.domains.alerts.service import AlertService
from erivo.domains.events.models import Event
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Organization
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import Transaction

START = datetime(2026, 12, 18, 12, tzinfo=UTC)
ADMIN = AuthenticatedUser(1, "admin@example.org", True, 1, ["*"])
PATH = (ADMIN, "example", "app")


@pytest.fixture
async def incident_setup(tmp_path, monkeypatch):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'alerts.sqlite'}", VALKEY_URL=""
    )
    database = Database(settings)
    redis = create_valkey("")

    class Clock(datetime):
        instant = START

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz)

    monkeypatch.setattr(alert_module, "datetime", Clock)
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="App", slug="app"),
                    Project(id=2, organization_id=1, name="Other", slug="other"),
                ]
            )
            await session.flush()
            session.add(
                Issue(
                    id=1,
                    project_id=1,
                    short_id=1,
                    title="Error",
                    culprit="",
                    level="error",
                    platform="python",
                    type="error",
                    meta={},
                    first_seen=START,
                    last_seen=START,
                )
            )
        async with httpx.AsyncClient() as client:
            alerts = AlertService(database, redis, settings, client, SecretBox(settings.SECRET_KEY))
            send = AsyncMock()
            monkeypatch.setattr(alerts, "_send", send)
            yield database, alerts, Clock, send
    finally:
        await redis.aclose()
        await database.dispose()


def rule_input(kind, filters, threshold=2):
    return RuleIn(
        name="Operational alert",
        kind=kind,
        filters=filters,
        threshold=threshold,
        window_minutes=5,
        actions=[{"type": "email", "to": "oncall@example.org"}],
    )


async def occurrence(database, received_at, user=None, environment="prod"):
    common = dict(
        project_id=1,
        issue_id=1,
        event_id=uuid4(),
        timestamp=received_at,
        received_at=received_at,
        level="error",
        platform="python",
        environment=environment,
    )
    async with database.transaction() as session:
        session.add(IssueOccurrence(**common, tags={"feature": "api"}))
        if user is not None:
            session.add(Event(**common, user_key=user, title="Error", payload=b"unused"))


async def test_frequency_episode_is_unique_durable_and_escalates_once(incident_setup):
    database, alerts, clock, send = incident_setup
    rule = await alerts.create_rule(
        *PATH,
        rule_input(
            "event_frequency",
            {
                "environment": "prod",
                "tags": {"feature": "api"},
                "incident": {"escalation_minutes": 1},
            },
        ),
    )
    await occurrence(database, START - timedelta(minutes=1), "user-a")
    await occurrence(database, START - timedelta(seconds=30), "user-a")
    await occurrence(database, START - timedelta(seconds=20))  # sampled out
    await occurrence(database, START - timedelta(seconds=10), "user-b", "dev")

    await asyncio.gather(alerts.check_frequency(), alerts.check_frequency())
    (incident,) = await alerts.list_incidents(*PATH, "open", rule.id, None, 50)
    assert incident.issue_id == 1
    assert incident.evaluation.value == 3
    assert incident.evaluation.users == 1
    assert incident.escalation_due_at == START + timedelta(minutes=1)

    clock.instant += timedelta(minutes=1)
    await asyncio.gather(alerts.check_frequency(), alerts.check_frequency())
    clock.instant += timedelta(minutes=5)
    await alerts.check_frequency()
    await alerts.check_frequency()
    detail = await alerts.get_incident(*PATH, incident.id)
    assert detail.status == "recovered"
    assert detail.recovered_at == clock.instant
    assert detail.evaluation.value == 0
    assert [item.type for item in detail.transitions] == ["open", "escalated", "recovered"]
    assert [item.evaluation.value for item in detail.transitions] == [3, 3, 0]

    # Even if the worker tries recovery first, it must wait for opening and escalation.
    async with database.session() as session:
        delivery_ids = list(
            (await session.scalars(select(AlertDelivery.id).order_by(AlertDelivery.id))).all()
        )
    assert len(delivery_ids) == 3
    await alerts.deliver(delivery_ids[-1])
    send.assert_not_awaited()
    for _ in range(3):
        await alerts.dispatch_outbox()
    payloads = [call.args[1] for call in send.await_args_list]
    assert [item["transition"] for item in payloads] == ["open", "escalated", "recovered"]
    assert {item["incident_id"] for item in payloads} == {incident.id}
    assert len({item["id"] for item in payloads}) == 3

    await occurrence(database, clock.instant - timedelta(seconds=2))
    await occurrence(database, clock.instant - timedelta(seconds=1))
    await alerts.check_frequency()
    (latest,) = await alerts.list_incidents(*PATH, "open", rule.id, None, 1)
    (older,) = await alerts.list_incidents(*PATH, None, rule.id, latest.id, 1)
    assert latest.id != incident.id == older.id
    assert latest.evaluation.users is None


async def test_metric_comparison_hysteresis_no_data_and_project_access(incident_setup):
    database, alerts, clock, _ = incident_setup
    await alerts.create_rule(
        *PATH,
        rule_input(
            "metric",
            {
                "environment": "prod",
                "metric": "p95_ms",
                "incident": {
                    "operator": "lte",
                    "comparison": "difference",
                    "recovery_threshold": -10,
                    "no_data": "recover",
                    "notify_recovery": False,
                },
            },
            threshold=-30,
        ),
    )
    async with database.transaction() as session:
        session.add_all(
            [
                Transaction(
                    id=uuid4(),
                    project_id=1,
                    started_at=START - timedelta(minutes=minutes),
                    name="route",
                    status="ok",
                    environment=env,
                    duration_ms=duration,
                    tags={},
                    measurements={},
                    spans=[],
                    payload={},
                )
                for minutes, env, duration in [
                    (6, "prod", 110),
                    (5, "prod", 60),
                    (3, "dev", 400),
                    (-0.5, "prod", 90),
                    (-1, "prod", 300),
                ]
            ]
        )
    await alerts.check_metrics()
    (incident,) = await alerts.list_incidents(*PATH, "open", None, None, 50)
    assert incident.evaluation.previous_value == 110
    assert incident.evaluation.value == 60
    assert incident.evaluation.compared_value == -50
    assert incident.evaluation.users is None
    assert await alerts.list_incidents(ADMIN, "example", "other", None, None, None, 50) == []
    with pytest.raises(DomainError) as exc:
        await alerts.get_incident(ADMIN, "example", "other", incident.id)
    assert exc.value.status == 404
    with pytest.raises(DomainError) as exc:
        await alerts.get_incident(
            AuthenticatedUser(999, "member@example.org", False, 2, ["*"]),
            "example",
            "app",
            incident.id,
        )
    assert exc.value.status == 403

    clock.instant += timedelta(seconds=45)
    await alerts.check_metrics()
    detail = await alerts.get_incident(*PATH, incident.id)
    assert detail.evaluation.compared_value == -20  # Between open and recovery thresholds.
    assert detail.status == "open"

    clock.instant = START + timedelta(minutes=7)
    await alerts.check_metrics()
    detail = await alerts.get_incident(*PATH, incident.id)
    assert detail.status == "recovered"
    assert detail.evaluation.no_data
    assert detail.transitions[-1].reason == "no_data"
    assert [item.payload["transition"] for item in await alerts.deliveries(*PATH)] == ["open"]


async def test_no_data_open_rolls_back_with_delivery_then_history_survives_rule_delete(
    incident_setup, monkeypatch
):
    database, alerts, _, _ = incident_setup
    rule = await alerts.create_rule(*PATH, rule_input("metric", {"incident": {"no_data": "open"}}))
    with monkeypatch.context() as patch:
        patch.setattr(
            AlertRepository,
            "insert_delivery",
            AsyncMock(side_effect=RuntimeError("outbox failure")),
        )
        with pytest.raises(RuntimeError, match="outbox failure"):
            await alerts.check_metrics()
    async with database.session() as session:
        for model in (AlertIncident, AlertIncidentTransition, AlertDelivery):
            assert await session.scalar(select(model)) is None
    await alerts.check_metrics()
    (incident,) = await alerts.list_incidents(*PATH, "open", None, None, 50)
    assert incident.evaluation.no_data
    await alerts.delete_rule(*PATH, rule.id)
    detail = await alerts.get_incident(*PATH, incident.id)
    assert detail.rule_id is None
    assert detail.rule_name == rule.name
    assert [item.reason for item in detail.transitions] == ["no_data", "rule_deleted"]


async def test_issue_deletion_keeps_pending_deliveries_and_recovers_the_incident(incident_setup):
    database, alerts, _, send = incident_setup
    await alerts.create_rule(*PATH, rule_input("event_frequency", {}, threshold=1))
    await occurrence(database, START - timedelta(seconds=1))
    await alerts.check_frequency()
    (incident,) = await alerts.list_incidents(*PATH, "open", None, None, 50)
    async with database.transaction() as session:
        await session.execute(delete(Issue).where(Issue.id == incident.issue_id))
    await alerts.check_frequency()
    await alerts.dispatch_outbox()
    await alerts.dispatch_outbox()
    detail = await alerts.get_incident(*PATH, incident.id)
    assert detail.issue_id == 1
    assert detail.transitions[-1].reason == "target_unavailable"
    assert [call.args[1]["transition"] for call in send.await_args_list] == ["open", "recovered"]


async def test_percent_change_uses_previous_window_and_missing_zero_baseline(incident_setup):
    database, alerts, clock, _ = incident_setup
    await alerts.create_rule(
        *PATH,
        rule_input(
            "event_frequency",
            {
                "scope": "project",
                "incident": {"comparison": "percent_change"},
            },
            threshold=50,
        ),
    )
    await occurrence(database, START - timedelta(minutes=1))
    await occurrence(database, START - timedelta(minutes=1))
    await alerts.check_frequency()
    assert await alerts.list_incidents(*PATH, None, None, None, 50) == []

    await occurrence(database, START - timedelta(minutes=6))
    await alerts.check_frequency()
    (incident,) = await alerts.list_incidents(*PATH, "open", None, None, 50)
    assert incident.evaluation.compared_value == 100
    assert incident.evaluation.previous_value == 1

    clock.instant = START + timedelta(minutes=11)
    await alerts.check_frequency()
    detail = await alerts.get_incident(*PATH, incident.id)
    assert detail.status == "open"  # Default no_data=keep, not a threshold recovery.
    assert detail.evaluation.no_data


@pytest.mark.parametrize(
    "filters,threshold",
    [
        ({"incident": {"operator": "gt"}}, 2),
        ({"incident": {"recovery_threshold": 2}}, 2),
        ({"incident": {"escalation_minutes": 0}}, 2),
        ({"incident": {"recovery_threshold": float("inf")}}, 2),
        ({}, -1),
    ],
)
def test_invalid_incident_conditions_are_rejected(filters, threshold):
    with pytest.raises(ValidationError):
        rule_input("event_frequency", filters, threshold)
