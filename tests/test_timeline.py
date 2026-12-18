from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import orjson
import pytest
import zstandard
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from erivo.api.errors import install_errors
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.models import Event
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Membership, Organization, Team, TeamMember
from erivo.domains.projects.models import Project, ProjectTeam
from erivo.domains.teams.models import PrivateProject
from erivo.domains.telemetry.models import LogRecord, ProfileRecord, ReplaySegment, Transaction
from erivo.domains.timeline import repository, service
from erivo.domains.timeline.controller import router
from erivo.domains.timeline.service import TimelineService

ROOT = "0000000000000001"
CHILD = "0000000000000002"
WORKER = "0000000000000003"
INNER = "0000000000000004"
MISSING = "0000000000000005"
START = datetime(2026, 12, 1, tzinfo=UTC)
WEB_TX = UUID(int=1)
LINKED_REPLAY = UUID(int=9)


def at(seconds):
    return START + timedelta(seconds=seconds)


async def seed(database, trace_id):
    async with database.transaction() as session:
        demo = Organization(slug="demo", name="Demo")
        other = Organization(slug="other", name="Other")
        member = User(email="member@example.com", password_hash="unused")
        session.add_all([demo, other, member])
        await session.flush()
        web = Project(organization_id=demo.id, slug="web", name="Frontend")
        worker = Project(organization_id=demo.id, slug="worker", name="Worker")
        hidden = Project(organization_id=demo.id, slug="hidden", name="Private")
        foreign = Project(organization_id=other.id, slug="foreign", name="Foreign")
        team = Team(organization_id=demo.id, slug="workers", name="Workers")
        session.add_all([web, worker, hidden, foreign, team])
        await session.flush()
        session.add_all(
            [
                Membership(organization_id=demo.id, user_id=member.id, role="member"),
                PrivateProject(project_id=worker.id),
                PrivateProject(project_id=hidden.id),
                TeamMember(team_id=team.id, user_id=member.id),
                ProjectTeam(team_id=team.id, project_id=worker.id),
            ]
        )
        session.add_all(
            [
                Transaction(
                    id=WEB_TX,
                    project_id=web.id,
                    trace_id=trace_id,
                    span_id=ROOT,
                    name="web request",
                    started_at=START,
                    duration_ms=1500,
                    payload={},
                    spans=[
                        {"span_id": ROOT, "description": "duplicate root"},
                        {
                            "span_id": CHILD,
                            "parent_span_id": ROOT,
                            "description": "RPC client",
                            "start_timestamp": at(1).isoformat(),
                            "timestamp": at(2).timestamp(),
                        },
                    ],
                ),
                Transaction(
                    id=uuid4(),
                    project_id=worker.id,
                    trace_id=trace_id,
                    span_id=WORKER,
                    parent_span_id=CHILD,
                    name="RPC server",
                    started_at=at(2),
                    payload={"type": "erivo.streamed_span", "root": {"span_id": WORKER}},
                    spans=[
                        {
                            "span_id": INNER,
                            "parent_span_id": WORKER,
                            "description": "SQL",
                            "start_timestamp": at(3).timestamp(),
                        }
                    ],
                ),
                Transaction(
                    id=uuid4(),
                    project_id=worker.id,
                    trace_id=trace_id,
                    span_id=MISSING,
                    name="not a span",
                    started_at=at(9),
                    payload={"type": "erivo.streamed_span", "root": None},
                    spans=[
                        {
                            "span_id": "0000000000000006",
                            "parent_span_id": MISSING,
                            "description": "orphan",
                            "start_timestamp": at(9).timestamp(),
                        }
                    ],
                ),
                ProfileRecord(
                    project_id=web.id,
                    id=UUID(int=2),
                    transaction_id=WEB_TX,
                    timestamp=at(8),
                    payload={},
                ),
                ProfileRecord(
                    project_id=web.id,
                    id=UUID(int=3),
                    timestamp=at(8),
                    payload={"transaction": {"id": str(WEB_TX)}},
                ),
                ProfileRecord(
                    project_id=worker.id,
                    id=UUID(int=4),
                    timestamp=at(8),
                    payload={"transaction": {"trace_id": trace_id.hex.upper()}},
                ),
                ProfileRecord(
                    project_id=worker.id,
                    id=UUID(int=5),
                    transaction_id=WEB_TX,
                    timestamp=at(8),
                    payload={},
                ),  # Not the same project.
            ]
        )
        for project in (worker, hidden, foreign):
            issue = Issue(
                project_id=project.id,
                short_id=1,
                title="failure",
                culprit="",
                level="error",
                platform="python",
                type="error",
                meta={},
                first_seen=at(4),
                last_seen=at(4),
            )
            session.add(issue)
            await session.flush()
            event_payload = orjson.dumps(
                {
                    "contexts": {"trace": {"trace_id": str(trace_id), "span_id": INNER}},
                    "tags": [["replayId", LINKED_REPLAY.hex]],
                }
            )
            session.add(
                ReplaySegment(
                    project_id=project.id,
                    replay_id=LINKED_REPLAY,
                    segment_id=0,
                    kind="recording",
                    timestamp=at(7),
                    payload={},
                )
            )
            session.add_all(
                [
                    Event(
                        event_id=uuid4(),
                        issue_id=issue.id,
                        project_id=project.id,
                        timestamp=at(4),
                        received_at=at(4),
                        title=f"{project.slug} failure",
                        level="error",
                        platform="python",
                        payload=zstandard.ZstdCompressor().compress(event_payload),
                    ),
                    LogRecord(
                        id=uuid4(),
                        project_id=project.id,
                        trace_id=trace_id,
                        timestamp=at(5),
                        level="warning",
                        body=f"{project.slug} log",
                        span_id=INNER,
                        payload={},
                    ),
                ]
            )
            replay = uuid4()
            for segment in (0, 1):
                session.add(
                    ReplaySegment(
                        project_id=project.id,
                        replay_id=replay,
                        segment_id=segment,
                        kind="event",
                        timestamp=at(6 + segment),
                        payload={"trace_ids": [str(trace_id).upper()]},
                    )
                )
            for kind, data in (
                ("event", {"trace_ids": trace_id.hex}),
                ("recording", {"trace_ids": [trace_id.hex]}),
            ):
                session.add(
                    ReplaySegment(
                        project_id=project.id,
                        replay_id=uuid4(),
                        segment_id=0,
                        kind=kind,
                        timestamp=at(7),
                        payload=data,
                    )
                )
            if project is not worker:
                session.add_all(
                    [
                        Transaction(
                            id=uuid4(),
                            project_id=project.id,
                            trace_id=trace_id,
                            span_id=INNER,
                            parent_span_id=ROOT,
                            name="private span",
                            started_at=at(-1),
                            payload={},
                        ),
                        ProfileRecord(
                            project_id=project.id,
                            id=uuid4(),
                            timestamp=at(8),
                            payload={"trace_id": str(trace_id)},
                        ),
                    ]
                )
        return member.id


@pytest.fixture
async def timeline_api(tmp_path):
    database = Database(Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'timeline.db'}"))
    await database.create_schema()
    trace = uuid4()
    member = await seed(database, trace)

    class TimelineProvider(Provider):
        @provide(scope=Scope.APP)
        def db(self) -> Database:
            return database

        timeline = provide(TimelineService, scope=Scope.APP)

        @provide(scope=Scope.REQUEST)
        def user(self, request: Request) -> AuthenticatedUser:
            mode = request.headers.get("X-Test-User")
            scopes = ["project:read" if mode == "wrong-scope" else "event:read"]
            return AuthenticatedUser(
                member if mode != "outsider" else -1,
                "test@example.com",
                mode == "admin",
                1,
                scopes,
            )

    app = FastAPI()
    install_errors(app)
    app.include_router(router, prefix="/api/0")
    container = make_async_container(FastapiProvider(), TimelineProvider())
    setup_dishka(container, app)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, trace
    finally:
        await container.close()
        await database.dispose()


async def test_timeline_merges_sources_and_builds_visible_graph(timeline_api):
    client, trace = timeline_api
    result = await client.get(f"/api/0/organizations/demo/traces/{trace}/timeline/")
    assert result.status_code == 200, result.text
    timeline = result.json()
    assert timeline["trace_id"] == str(trace)
    assert timeline["truncated"] is False
    items = timeline["items"]
    assert [item["kind"] for item in items] == [
        "transaction",
        "span",
        "span",
        "span",
        "error",
        "log",
        "replay",
        "replay",
        "profile",
        "profile",
        "profile",
        "span",
    ]
    root, child, worker, inner, error, log, replay, linked, profile, nested, direct, orphan = items
    assert root["href"] == f"/api/0/projects/demo/web/transactions/{WEB_TX}/"
    assert child["parent_key"] == root["key"]
    assert child["duration_ms"] == 1000
    assert worker["parent_key"] == child["key"]
    assert inner["parent_key"] == worker["key"]
    assert error["parent_key"] == log["parent_key"] == inner["key"]
    assert error["issue_id"] and error["href"].endswith(f"/events/{error['id']}/")
    assert log["href"].endswith(f"/logs/?trace_id={trace}")
    assert replay["timestamp"].startswith(at(6).isoformat()[:19])
    assert replay["href"].endswith(f"/replays/{replay['id']}/")
    assert linked["id"] == str(LINKED_REPLAY)
    assert profile["parent_key"] == nested["parent_key"] == root["key"]
    assert direct["parent_key"] is None and orphan["parent_key"] is None
    assert [node["project_slug"] for node in timeline["service_map"]["nodes"]] == ["web", "worker"]
    assert timeline["service_map"]["edges"] == [
        {
            "source_project_id": root["project_id"],
            "target_project_id": worker["project_id"],
            "count": 1,
        },
    ]


async def test_timeline_scope_and_acl(timeline_api):
    client, trace = timeline_api
    project_path = f"/api/0/projects/demo/web/traces/{trace}/timeline/"
    organization_path = f"/api/0/organizations/demo/traces/{trace}/timeline/"
    project = (await client.get(project_path)).json()
    assert project["scope"] == "project"
    assert {item["project_slug"] for item in project["items"]} == {"web"}
    assert project["service_map"]["edges"] == []
    org = await client.get(project_path, params={"scope": "organization"})
    assert org.json() == (await client.get(organization_path)).json()
    assert (
        await client.get(
            project_path.replace("/web/", "/hidden/"), params={"scope": "organization"}
        )
    ).status_code == 404
    assert (
        await client.get(organization_path, headers={"X-Test-User": "outsider"})
    ).status_code == 403
    assert (
        await client.get(project_path, headers={"X-Test-User": "wrong-scope"})
    ).status_code == 403
    assert (await client.get(project_path, params={"scope": "everyone"})).status_code == 422
    assert (
        await client.get(organization_path.replace(str(trace), str(uuid4())))
    ).status_code == 404

    admin = (await client.get(organization_path, headers={"X-Test-User": "admin"})).json()
    assert {item["project_slug"] for item in admin["items"]} == {"web", "worker", "hidden"}


async def test_timeline_signals_partial_results(timeline_api, monkeypatch):
    client, trace = timeline_api
    for module in (service, repository):
        monkeypatch.setattr(module, "ITEM_LIMIT", 2)
        monkeypatch.setattr(module, "ERROR_SCAN_LIMIT", 0)
    path = f"/api/0/organizations/demo/traces/{trace}/timeline/"
    result = (await client.get(path)).json()
    assert result["truncated"] is True
    assert len(result["items"]) == 2
    assert result["items"][1]["parent_key"] == result["items"][0]["key"]
    unknown = await client.get(path.replace(str(trace), str(uuid4())))
    assert unknown.status_code == 200
    assert unknown.json()["items"] == [] and unknown.json()["truncated"] is True


async def test_timeline_bounds_error_decode_bytes(timeline_api, monkeypatch):
    client, trace = timeline_api
    monkeypatch.setattr(service, "_ERROR_DECODE_BUDGET", 1)
    response = await client.get(f"/api/0/organizations/demo/traces/{trace}/timeline/")
    assert response.status_code == 200
    result = response.json()
    assert result["truncated"] is True
    assert "error" not in {item["kind"] for item in result["items"]}
    assert "log" in {item["kind"] for item in result["items"]}
    assert str(LINKED_REPLAY) not in {item["id"] for item in result["items"]}
