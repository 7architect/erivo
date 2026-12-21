import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from erivo.api.errors import DomainError, install_errors
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.discover import repository
from erivo.domains.discover.controller import router
from erivo.domains.discover.schemas import DiscoverQuery, SavedQueryIn
from erivo.domains.discover.service import DiscoverService
from erivo.domains.events.models import Event
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import LogRecord, MetricPoint, Transaction

START = datetime(2026, 12, 1, 12, tzinfo=UTC)
END = START + timedelta(hours=2)
TIME = {"start": START.isoformat(), "end": END.isoformat()}


@pytest.fixture(
    scope="module", params=["sqlite", pytest.param("postgres", marks=pytest.mark.integration)]
)
def database_url(request):
    if request.param == "sqlite":
        yield "sqlite+aiosqlite:///:memory:"
        return
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
async def db(database_url):
    database = Database(Settings(DATABASE_URL=database_url))
    try:
        if database_url.startswith("postgresql"):
            async with database.transaction() as session:
                await session.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await database.create_schema()
        if database_url.startswith("postgresql"):
            async with database.transaction() as session:
                await session.execute(
                    text(
                        "CREATE TABLE IF NOT EXISTS discover_events_test_partition "
                        "PARTITION OF events DEFAULT"
                    )
                )
        yield database
    finally:
        await database.dispose()


@pytest.fixture
async def setup(db):
    key = uuid4().hex
    async with db.transaction() as session:
        org = Organization(name="Demo", slug=key)
        alice, bob, outsider = [
            User(email=f"{user}-{key}@example.com", password_hash="unused")
            for user in ("alice", "bob", "outsider")
        ]
        session.add_all([org, alice, bob, outsider])
        await session.flush()
        app = Project(organization_id=org.id, slug="app", name="App")
        other = Project(organization_id=org.id, slug="other", name="Other")
        session.add_all([app, other])
        session.add_all(
            [
                Membership(organization_id=org.id, user_id=user.id, role="member")
                for user in (alice, bob)
            ]
        )
        await session.flush()
    users = [
        AuthenticatedUser(user.id, user.email, False, 0, ["event:write"])
        for user in (alice, bob, outsider)
    ]
    return org.slug, app.id, other.id, users


async def test_events_use_occurrences_with_nested_filters_and_previous_period(db, setup):
    org, project, other, (user, *_rest) = setup
    ids = [uuid4() for _ in range(7)]
    async with db.transaction() as session:
        issues = {}
        for pid in (project, other):
            issue = Issue(
                project_id=pid,
                short_id=1,
                title="Error",
                culprit="app",
                level="error",
                platform="python",
                type="error",
                meta={},
                first_seen=START,
                last_seen=END,
            )
            session.add(issue)
            await session.flush()
            issues[pid] = issue.id
        examples = [
            (project, START, "error", "eu", "prod"),
            (project, START + timedelta(hours=1), "warning", "eu", "prod"),
            (project, START + timedelta(minutes=10), "error", "us", "dev"),
            (project, START - timedelta(hours=2), "error", "eu", "prod"),
            (project, END, "error", "eu", "prod"),
            (other, START, "error", "eu", "prod"),
            (project, START, "info", "eu", "prod"),
        ]
        for eid, (pid, stamp, level, region, environment) in zip(ids, examples, strict=True):
            session.add(
                IssueOccurrence(
                    project_id=pid,
                    issue_id=issues[pid],
                    event_id=eid,
                    timestamp=stamp,
                    received_at=stamp,
                    level=level,
                    platform="python",
                    environment=environment,
                    tags={"edge.region": region},
                )
            )
        session.add(
            Event(
                project_id=project,
                issue_id=issues[project],
                event_id=ids[1],
                timestamp=START + timedelta(hours=1),
                received_at=START + timedelta(hours=1),
                level="warning",
                platform="python",
                title="Stored",
                payload=b"data",
            )
        )
    service = DiscoverService(db)
    query = DiscoverQuery.model_validate(
        {
            "dataset": "events",
            "time": TIME,
            "compare": "previous",
            "group_by": ["tag.edge.region"],
            "aggregates": [{"function": "count"}, {"function": "count_unique", "field": "level"}],
            "filter": {
                "op": "and",
                "children": [
                    {"field": "environment", "op": "eq", "value": "prod"},
                    {
                        "op": "or",
                        "children": [
                            {"field": "level", "op": "eq", "value": "error"},
                            {"field": "level", "op": "eq", "value": "warning"},
                        ],
                    },
                ],
            },
        }
    )
    page = await service.query(user, org, "app", query)
    assert [row.values for row in page.current.rows] == [
        {"tag.edge.region": "eu", "count()": 2, "count_unique(level)": 2},
    ]
    assert page.comparison.rows[0].values["count()"] == 1
    assert page.comparison.end == START
    sampled = await service.detail(user, org, "app", "events", ids[0].hex)
    assert sampled.dimensions == {"edge.region": "eu"}
    assert sampled.payload_available is False
    assert (await service.detail(user, org, "app", "events", ids[1].hex)).payload_available is True
    with pytest.raises(DomainError, match="Resource not found"):
        await service.detail(user, org, "app", "events", ids[5].hex)


async def test_sql_telemetry_filters_groups_aggregates_and_paging(db, setup):
    org, project, other, (user, *_rest) = setup
    trace = uuid4()
    async with db.transaction() as session:
        for pid, stamp, value, flag in (
            (project, START, 2.5, True),
            (project, START + timedelta(hours=1), 7.5, True),
            (project, START, 100, {"nested": True}),
            (other, START, 100, True),
        ):
            session.add(
                MetricPoint(
                    project_id=pid,
                    timestamp=stamp,
                    name="requests",
                    metric_type="distribution",
                    value=value,
                    trace_id=trace,
                    attributes={"custom.flag": flag},
                )
            )
        session.add_all(
            [
                Transaction(
                    id=uuid4(),
                    project_id=project,
                    started_at=START,
                    name="/path",
                    duration_ms=42,
                    trace_id=trace,
                    payload={},
                ),
                Transaction(
                    id=uuid4(),
                    project_id=other,
                    started_at=START,
                    name="/path",
                    duration_ms=1000,
                    trace_id=trace,
                    payload={},
                ),
                LogRecord(
                    id=uuid4(),
                    project_id=project,
                    timestamp=START,
                    level="info",
                    body="100%_ usage",
                    payload={},
                ),
                LogRecord(
                    id=uuid4(),
                    project_id=project,
                    timestamp=START,
                    level="info",
                    body="100xy usage",
                    payload={},
                ),
            ]
        )
    service = DiscoverService(db)

    async def current(dataset, **kwargs):
        query = DiscoverQuery.model_validate({"dataset": dataset, "time": TIME, **kwargs})
        return (await service.query(user, org, "app", query)).current

    summary = await current(
        "metrics",
        aggregates=[
            {"function": function, "field": "value"}
            for function in ("count", "sum", "avg", "min", "max")
        ],
        filter={"field": "attr.custom.flag", "op": "eq", "value": True},
    )
    assert summary.rows[0].values == {
        "count(value)": 2,
        "sum(value)": 10.0,
        "avg(value)": 5.0,
        "min(value)": 2.5,
        "max(value)": 7.5,
    }
    groups = await current(
        "metrics", group_by=["time.hour", "attr.custom.flag"], aggregates=[{"function": "count"}]
    )
    assert [row.values for row in groups.rows] == [
        {"time.hour": "2026-12-01T12:00:00Z", "attr.custom.flag": "true", "count()": 1},
        {"time.hour": "2026-12-01T12:00:00Z", "attr.custom.flag": None, "count()": 1},
        {"time.hour": "2026-12-01T13:00:00Z", "attr.custom.flag": "true", "count()": 1},
    ]
    first = await current("metrics", fields=["id", "value"], limit=1)
    assert first.has_more and first.rows[0].values["value"] == 7.5
    second = await current("metrics", fields=["id", "value"], limit=1, offset=1)
    assert second.has_more and second.rows[0].id != first.rows[0].id
    assert (await service.detail(user, org, "app", "metrics", first.rows[0].id)).dimensions == {
        "custom.flag": True
    }
    transactions = await current(
        "transactions",
        filter={
            "op": "and",
            "children": [
                {"field": "trace_id", "op": "eq", "value": trace.hex},
                {"field": "duration_ms", "op": "gte", "value": 10},
            ],
        },
    )
    assert [row.values["duration_ms"] for row in transactions.rows] == [42]
    logs = await current("logs", filter={"field": "body", "op": "contains", "value": "%_"})
    assert [row.values["body"] for row in logs.rows] == ["100%_ usage"]


async def test_saved_quota_is_atomic_and_permissions_are_project_and_owner_scoped(
    db, setup, monkeypatch
):
    org, _, _, (alice, bob, outsider) = setup
    service = DiscoverService(db)
    monkeypatch.setattr(repository, "SAVED_LIMIT", 1)
    payload = SavedQueryIn(name="My query", query=DiscoverQuery(dataset="events"))
    results = await asyncio.gather(
        *[service.create_saved(alice, org, "app", payload) for _ in range(2)],
        return_exceptions=True,
    )
    (saved,) = [item for item in results if not isinstance(item, Exception)]
    (error,) = [item for item in results if isinstance(item, Exception)]
    assert isinstance(error, DomainError) and error.code == "discover_saved_limit"
    assert await service.list_saved(alice, org, "app") == [saved]
    assert not await service.list_saved(bob, org, "app")
    assert not await service.list_saved(alice, org, "other")
    with pytest.raises(DomainError) as forbidden:
        await service.query(outsider, org, "app", payload.query)
    assert forbidden.value.status == 403
    with pytest.raises(DomainError) as missing:
        await service.update_saved(bob, org, "app", saved.id, payload)
    assert missing.value.status == 404
    with pytest.raises(DomainError, match="Resource not found"):
        await service.delete_saved(alice, org, "other", saved.id)
    replacement = SavedQueryIn(name="Updated", query=DiscoverQuery(dataset="logs"))
    await service.update_saved(alice, org, "app", saved.id, replacement)
    assert (await service.read_saved(alice, org, "app", saved.id)).name == "Updated"
    await service.delete_saved(alice, org, "app", saved.id)
    assert not await service.list_saved(alice, org, "app")


async def test_query_budget_interrupts_sql_without_poisoning_connection(db, monkeypatch):
    monkeypatch.setattr(repository, "SQL_TIMEOUT_SECONDS", 1)
    sql = "SELECT pg_sleep(2)"
    if db.engine.dialect.name == "sqlite":
        sql = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT sum(i) FROM n"
        times = iter((0, 2))
        monkeypatch.setattr(repository, "monotonic", lambda: next(times, 2))
    async with db.session() as session:
        with pytest.raises(DomainError) as exc:
            async with repository.DiscoverRepository(session).budget():
                await session.execute(text(sql))
        assert exc.value.code == "discover_timeout"
    async with db.session() as session:
        assert await session.scalar(select(1)) == 1


async def test_router_validates_requests_and_requires_event_scopes(db, setup):
    org, _, _, (alice, *_rest) = setup

    class LocalProvider(Provider):
        @provide(scope=Scope.APP)
        def user(self) -> AuthenticatedUser:
            return AuthenticatedUser(alice.id, alice.email, False, 1, ["event:read"])

        @provide(scope=Scope.APP)
        def service(self) -> DiscoverService:
            return DiscoverService(db)

    app = FastAPI()
    install_errors(app)
    container = make_async_container(LocalProvider())
    setup_dishka(container, app)
    app.include_router(router, prefix="/api/0")
    operation = app.openapi()["paths"]["/api/0/projects/{org}/{project}/discover/query/"]["post"]
    assert (
        "DiscoverQuery" in operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    )
    base = f"/api/0/projects/{org}/app/discover"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(f"{base}/query/", json={"dataset": "events"})
            assert response.status_code == 200, response.text
            assert response.json()["current"]["rows"] == []
            assert (
                await client.post(
                    f"{base}/query/",
                    content=b" " * (32768 + 1),
                    headers={"Content-Type": "application/json"},
                )
            ).status_code == 413
            for options in (
                {"fields": ["payload"]},
                {"group_by": ["level"]},
                {"offset": 1001},
                {"time": {"start": "2026-11-01T00:00:00+00:00", "end": END.isoformat()}},
                {"filter": {"field": "issue_id", "op": "eq", "value": 2**64}},
                {"filter": {"field": "level", "op": "contains", "value": "\x00"}},
                {"filter": {"field": 'tag.foo"]', "op": "exists"}},
            ):
                invalid = await client.post(f"{base}/query/", json={"dataset": "events", **options})
                assert invalid.status_code == 422, invalid.text
            node = {"field": "level", "op": "exists"}
            for _ in range(4):
                node = {"op": "and", "children": [node, {"field": "level", "op": "exists"}]}
            invalid = await client.post(
                f"{base}/query/", json={"dataset": "events", "filter": node}
            )
            assert invalid.status_code == 422
            forbidden = await client.post(
                f"{base}/saved-queries/", json={"name": "x", "query": {"dataset": "events"}}
            )
            assert forbidden.status_code == 403
    finally:
        await container.close()
