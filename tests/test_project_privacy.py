from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson
import pytest
from httpx import ASGITransport, AsyncClient

from erivo.api.live import LiveService
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.dashboard.models import Dashboard
from erivo.domains.events.models import Attachment, Event
from erivo.domains.identity.service import IdentityService, digest
from erivo.domains.issues.models import Issue, IssueTagValue
from erivo.domains.organizations.models import Membership, Organization, Team, TeamMember
from erivo.domains.outcomes.models import Outcome
from erivo.domains.projects.models import Project, ProjectTeam
from erivo.domains.releases.repository import ReleaseRepository
from erivo.domains.teams.models import PrivateProject
from erivo.domains.telemetry.models import CheckIn, LogRecord, Transaction
from erivo.runners.api import create_app

ORG = "/organizations/demo"
PRIVATE = "/projects/demo/closed"


@pytest.fixture
async def acl(tmp_path):
    app = create_app(
        Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'erivo.db'}",
            VALKEY_URL="",
            SERVER_ROLE="api",
            FILE_STORAGE_PATH=str(tmp_path),
        )
    )
    async with app.router.lifespan_context(app):
        database = await app.state.container.get(Database)
        await database.create_schema()
        identity = await app.state.container.get(IdentityService)
        member = await identity.create_user("member@example.com", "secure-password")
        manager = await identity.create_user("manager@example.com", "secure-password")
        root = await identity.create_user("root@example.com", "secure-password", is_superuser=True)
        scopes = ["org:read", "project:admin", "event:admin"]
        token = await identity.issue_token(member.id, "MEMBER", scopes)
        manager_token = await identity.issue_token(manager.id, "MANAGER", scopes)
        root_token = await identity.issue_token(root.id, "ROOT", scopes)
        now = datetime.now(UTC)
        trace_id, event_id = uuid4(), uuid4()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Demo", slug="demo"))
            await session.flush()
            session.add_all(
                [
                    Membership(organization_id=1, user_id=member.id, role="member"),
                    Membership(organization_id=1, user_id=manager.id, role="manager"),
                    Project(id=1, organization_id=1, name="Open", slug="open"),
                    Project(id=2, organization_id=1, name="Closed", slug="closed"),
                    Team(id=1, organization_id=1, slug="restricted", name="Restricted"),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    PrivateProject(project_id=2),
                    ProjectTeam(project_id=2, team_id=1),
                    Dashboard(
                        organization_id=1,
                        user_id=manager.id,
                        name="Private dashboard",
                        shared=True,
                        widgets=[{"type": "events", "title": "closed", "project_slug": "closed"}],
                    ),
                ]
            )
            for id_, slug, duration, count in [(1, "open", 10, 1), (2, "closed", 9000, 20)]:
                stamp = now + timedelta(seconds=id_)
                session.add(
                    Issue(
                        id=id_,
                        project_id=id_,
                        short_id=1,
                        title=slug,
                        culprit="",
                        type="error",
                        level="error",
                        platform="python",
                        meta={},
                        first_seen=stamp,
                        last_seen=stamp,
                    )
                )
                await session.flush()
                session.add_all(
                    [
                        IssueTagValue(
                            issue_id=id_,
                            key="environment",
                            value=slug,
                            count=count,
                            first_seen=stamp,
                            last_seen=stamp,
                        ),
                        Event(
                            event_id=event_id,
                            project_id=id_,
                            issue_id=id_,
                            received_at=stamp,
                            timestamp=stamp,
                            level="error",
                            platform="python",
                            title=slug,
                            payload=b"",
                        ),
                        Transaction(
                            id=uuid4(),
                            project_id=id_,
                            trace_id=trace_id,
                            name=slug,
                            started_at=stamp,
                            duration_ms=duration,
                            payload={},
                        ),
                        LogRecord(
                            id=uuid4(), project_id=id_, timestamp=stamp, body=slug, payload={}
                        ),
                        CheckIn(
                            id=uuid4(),
                            project_id=id_,
                            monitor_slug=slug,
                            status="ok",
                            timestamp=stamp,
                            payload={},
                        ),
                        Outcome(
                            project_id=id_,
                            bucket=now.replace(minute=0, second=0, microsecond=0),
                            category="error",
                            outcome="accepted",
                            reason="",
                            count=count,
                        ),
                    ]
                )
            session.add(
                Attachment(
                    project_id=2,
                    event_id=event_id,
                    stream_id="file-1",
                    name="private.txt",
                    storage_key="private",
                    size=5,
                )
            )
            releases = ReleaseRepository(session)
            for version, slugs in [("private-only", ["closed"]), ("mixed", ["open", "closed"])]:
                release = await releases.create(1, version, None, None)
                await releases.set_projects(release.id, 1, slugs)

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test/api/0",
            headers={"Authorization": f"Bearer {token.token}"},
        ) as client:
            yield (
                app,
                client,
                database,
                member,
                token,
                manager_token,
                root_token,
                trace_id,
                event_id,
            )


async def test_org_lists_and_aggregates_exclude_private_projects(acl):
    _, client, _, _, _, manager, root, trace_id, _ = acl
    projects = await client.get(f"{ORG}/projects/")
    assert [row["slug"] for row in projects.json()] == ["open"]
    for token in [manager, root]:
        response = await client.get(
            f"{ORG}/projects/", headers={"Authorization": f"Bearer {token.token}"}
        )
        assert [row["slug"] for row in response.json()] == ["open", "closed"]
    issues = await client.get(f"{ORG}/issues/", params={"limit": 1})
    assert len(issues.json()) == 1 and str(issues.json()[0]["id"]) == "1"
    assert (await client.get(f"{ORG}/issues/", params={"project": "closed"})).json() == []
    tags = await client.get(f"{ORG}/issues/filter-values/", params={"key": "environment"})
    assert tags.json() == ["open"]
    dashboard = (await client.get(f"{ORG}/dashboard/")).json()
    assert dashboard["issues"]["unresolved"] == dashboard["events"] == dashboard["logs"] == 1
    assert dashboard["transactions"]["count"] == 1
    assert dashboard["transactions"]["p95_ms"] == 10
    assert dashboard["outcomes"] == [{"outcome": "accepted", "count": 1}]
    assert (await client.get(f"{ORG}/dashboards/")).json() == []
    assert (await client.get(f"{ORG}/dashboard/", params={"project": "closed"})).status_code == 404
    for endpoint in ["stats", "stats_v2"]:
        stats = await client.get(f"{ORG}/{endpoint}/")
        assert [row["count"] for row in stats.json()] == [1]
    logs = await client.get(f"{ORG}/logs/", params={"limit": 1})
    assert [row["body"] for row in logs.json()] == ["open"]
    monitors = await client.get(f"{ORG}/monitors/", params={"limit": 1})
    assert [row["monitorSlug"] for row in monitors.json()] == ["open"]
    trace = await client.get(
        f"/projects/demo/open/traces/{trace_id}/", params={"scope": "organization"}
    )
    assert [row["project_slug"] for row in trace.json()["transactions"]] == ["open"]


async def test_private_detail_and_write_endpoints_do_not_disclose_or_mutate(acl):
    _, client, database, _, _, _, _, _, event_id = acl
    for url in [
        "/issues/2/",
        "/issues/2/events/",
        f"{PRIVATE}/events/{event_id}/",
        f"{PRIVATE}/events/{event_id}/attachments/",
        f"{PRIVATE}/events/{event_id}/attachments/file-1/",
        f"{PRIVATE}/keys/",
        f"{PRIVATE}/stats/",
        f"{PRIVATE}/transactions/",
    ]:
        assert (await client.get(url)).status_code == 404, url
    assert (await client.put("/issues/2/", json={"status": "resolved"})).status_code == 403
    assert (
        await client.put(f"{ORG}/issues/?id=1&id=2", json={"status": "resolved"})
    ).status_code == 403
    assert (await client.delete(f"{ORG}/issues/?id=1&id=2")).status_code == 404
    assert (await client.post(f"{PRIVATE}/keys/", json={"label": "unauthorized"})).status_code in (
        403,
        404,
    )
    async with database.session() as session:
        for id_ in (1, 2):
            issue = await session.get(Issue, id_)
            assert issue is not None and issue.status == "unresolved"


async def test_release_links_scope_lists_details_files_and_health(acl):
    _, client, _, _, _, _, _, _, _ = acl
    url = f"{ORG}/releases/"
    releases = await client.get(url)
    assert [(row["version"], [p["slug"] for p in row["projects"]]) for row in releases.json()] == [
        ("mixed", ["open"])
    ]
    assert (await client.get(f"{url}private-only/")).status_code == 404
    assert (await client.get(f"{url}private-only/files/")).status_code == 404
    assert (await client.get(f"{url}mixed/files/")).status_code == 404
    assert (await client.get(f"{url}mixed/", params={"project": "closed"})).status_code == 404
    visible = await client.get(f"{url}mixed/", params={"project": "open"})
    assert [row["slug"] for row in visible.json()["projects"]] == ["open"]
    assert visible.json()["health"]["sessions"] == 0


async def test_team_and_token_revocation_update_live_scope_without_reconnect(acl):
    app, client, database, member, token, _, _, _, _ = acl
    live = await app.state.container.get(LiveService)
    items = [{"projectId": "1", "id": "1"}, {"projectId": "2", "id": "2"}]
    batch = orjson.dumps({"type": "batch", "issues": items})
    token_hash = digest(token.token)
    visible = await live.visible_batch(1, token_hash, batch)
    assert visible is not None and orjson.loads(visible)["issues"] == items[:1]
    assert await live.visible_batch(1, token_hash, orjson.dumps({"issues": items[1:]})) is None
    async with database.transaction() as session:
        session.add(TeamMember(team_id=1, user_id=member.id))
    assert (await client.get(f"{ORG}/projects/")).json()[1]["slug"] == "closed"
    visible = await live.visible_batch(1, token_hash, batch)
    assert visible is not None and orjson.loads(visible)["issues"] == items
    async with database.transaction() as session:
        membership = await session.get(TeamMember, (1, member.id))
        assert membership is not None
        await session.delete(membership)
    visible = await live.visible_batch(1, token_hash, batch)
    assert visible is not None and orjson.loads(visible)["issues"] == items[:1]
    assert (await client.get(f"{PRIVATE}/keys/")).status_code == 404
    identity = await app.state.container.get(IdentityService)
    user = await identity.authenticate(token.token)
    await identity.revoke_token(user, token.id)
    assert await live.visible_batch(1, token_hash, batch) is None


async def test_symbolication_does_not_copy_closed_release_files_into_open_events(acl):
    _, _, database, *_ = acl
    debug_id = str(uuid4())
    async with database.transaction() as session:
        releases = ReleaseRepository(session)
        release = await releases.find(1, "mixed")
        assert release is not None
        sha1 = "1" * 40
        await releases.upsert_blob(1, sha1, 5, "source-map")
        await releases.upsert_file(
            organization_id=1,
            release_id=release.id,
            debug_id=debug_id,
            name="app.js.map",
            project_ids={2},
            dist="",
            sha1=sha1,
            headers={},
        )
        assert await releases.symbolication_files(1, [debug_id], "mixed", "") == []
        visible = await releases.symbolication_files(2, [debug_id], "mixed", "")
        assert [file.name for file, _ in visible] == ["app.js.map"]


async def test_mcp_follows_api_token_scope_and_revocation(acl, monkeypatch):
    from functools import partial
    from types import SimpleNamespace

    from erivo.mcp.client import ErivoApiError
    from erivo.mcp.config import McpConfig
    from erivo.mcp.tools import McpTools

    app, _, db, member, *_ = acl
    service = await app.state.container.get(IdentityService)
    token = await service.issue_token(member.id, "mcp", ["event:read"])
    monkeypatch.setattr(
        "erivo.mcp.client.httpx.AsyncClient", partial(AsyncClient, transport=ASGITransport(app=app))
    )
    ctx = SimpleNamespace(headers={"Authorization": f"Bearer {token.token}"})
    tools = McpTools(
        McpConfig("http://test", None, "demo", "open", True, "stdio", "127.0.0.1", 8001)
    )
    assert (await tools.get_issue(ctx, 1))["project"]["slug"] == "open"
    assert await tools.get_latest_investigation(ctx, 1) is None
    with pytest.raises(ErivoApiError, match="403"):
        await tools.update_issue(ctx, 1, status="resolved")
    async with db.session() as session:
        assert (await session.get(Issue, 1)).status == "unresolved"
    await service.revoke_token(await service.authenticate(token.token), token.id)
    with pytest.raises(ErivoApiError, match="401"):
        await tools.get_issue(ctx, 1)
