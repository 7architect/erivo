from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.service import IdentityService
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import Transaction
from erivo.runners.api import create_app


@pytest.fixture
async def trace_api(tmp_path):
    app = create_app(
        Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'erivo.db'}",
            VALKEY_URL="",
            SERVER_ROLE="api",
            FILE_STORAGE_PATH=str(tmp_path),
        )
    )
    trace_id = uuid4()
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with app.router.lifespan_context(app):
        database = await app.state.container.get(Database)
        await database.create_schema()
        identity = await app.state.container.get(IdentityService)
        member = await identity.create_user("member@example.com", "secure-password")
        outsider = await identity.create_user("outsider@example.com", "secure-password")
        read = await identity.issue_token(member.id, "trace", ["event:read"])
        no_event_read = await identity.issue_token(member.id, "projects", ["project:read"])
        other_read = await identity.issue_token(outsider.id, "trace", ["event:read"])

        async with database.transaction() as session:
            demo = Organization(slug="demo", name="Demo")
            other = Organization(slug="other", name="Other")
            session.add_all([demo, other])
            await session.flush()
            web = Project(organization_id=demo.id, slug="web", name="Web Frontend")
            worker = Project(organization_id=demo.id, slug="worker", name="Background Worker")
            empty = Project(organization_id=demo.id, slug="empty", name="Empty Project")
            foreign = Project(organization_id=other.id, slug="web", name="Private Website")
            session.add_all(
                [
                    web,
                    worker,
                    empty,
                    foreign,
                    Membership(organization_id=demo.id, user_id=member.id, role="member"),
                    Membership(organization_id=other.id, user_id=outsider.id, role="member"),
                ]
            )
            await session.flush()
            for id_, project, name, offset, duration in (
                (1, worker, "root", 0, 5_500),
                (2, web, "request", 1, 2_000),
                (3, worker, "tail", 4, None),
                (4, foreign, "private", -30, 60_000),
            ):
                started_at = start + timedelta(seconds=offset)
                session.add(
                    Transaction(
                        id=UUID(int=id_),
                        project_id=project.id,
                        trace_id=trace_id,
                        name=name,
                        started_at=started_at,
                        finished_at=(
                            started_at + timedelta(milliseconds=duration)
                            if id_ == 1 and duration is not None
                            else None
                        ),
                        duration_ms=duration,
                        payload={},
                    )
                )
            foreign_id = foreign.id

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            client.headers["Authorization"] = f"Bearer {read.token}"
            yield client, trace_id, foreign_id, no_event_read.token, other_read.token


async def test_trace_scope_defaults_to_project_and_can_include_other_projects(trace_api):
    client, trace_id, _, _, _ = trace_api
    url = f"/api/0/projects/demo/web/traces/{trace_id}/"
    default = await client.get(url)
    project = await client.get(url, params={"scope": "project"})
    assert default.status_code == project.status_code == 200
    assert default.json() == project.json()
    result = project.json()
    assert result["transaction_count"] == 1
    assert result["total_duration_ms"] == 2_000
    transaction = result["transactions"][0]
    assert transaction["name"] == "request"
    assert transaction["project_slug"] == "web"
    assert transaction["project_name"] == "Web Frontend"
    assert transaction["durationMs"] == 2_000
    assert transaction["parentSpanId"] is None
    assert "startedAt" in transaction

    organization = await client.get(url, params={"scope": "organization"})
    assert organization.status_code == 200, organization.text
    result = organization.json()
    assert result["trace_id"] == str(trace_id)
    assert result["transaction_count"] == 3
    assert result["total_duration_ms"] == 5_500
    assert [(t["name"], t["project_slug"], t["project_name"]) for t in result["transactions"]] == [
        ("root", "worker", "Background Worker"),
        ("request", "web", "Web Frontend"),
        ("tail", "worker", "Background Worker"),
    ]

    empty_anchor = f"/api/0/projects/demo/empty/traces/{trace_id}/"
    assert (await client.get(empty_anchor)).status_code == 404
    across_projects = await client.get(empty_anchor, params={"scope": "organization"})
    assert across_projects.status_code == 200
    assert across_projects.json() == result


async def test_trace_scope_respects_organization_and_token_permissions(trace_api):
    client, trace_id, foreign_id, no_event_read, other_read = trace_api
    params = {"scope": "organization"}
    url = f"/api/0/projects/demo/web/traces/{trace_id}/"
    wrong_scope = await client.get(
        url, params=params, headers={"Authorization": f"Bearer {no_event_read}"}
    )
    assert wrong_scope.status_code == 403
    wrong_member = await client.get(
        url, params=params, headers={"Authorization": f"Bearer {other_read}"}
    )
    assert wrong_member.status_code == 403
    assert (
        await client.get(f"/api/0/projects/other/web/traces/{trace_id}/", params=params)
    ).status_code == 403
    assert (
        await client.get(f"/api/0/projects/demo/{foreign_id}/traces/{trace_id}/", params=params)
    ).status_code == 404
    assert (
        await client.get(f"/api/0/projects/demo/web/traces/{uuid4()}/", params=params)
    ).status_code == 404
    assert (await client.get(url, params={"scope": "all"})).status_code == 422
