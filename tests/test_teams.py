from datetime import UTC, datetime

import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from erivo.api.errors import DomainError, install_errors
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.issues.access import IssueAccess
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Membership, Organization, Team, TeamMember
from erivo.domains.organizations.service import OrganizationService
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project, ProjectTeam
from erivo.domains.teams.controller import router
from erivo.domains.teams.repository import visible_projects
from erivo.domains.teams.service import TeamsService

ORG = "/api/0/organizations/main/teams/"
TEAM = "/api/0/teams/main/backend/"
PROJECT = "/api/0/projects/main/web/"


@pytest.fixture
async def teams_api(tmp_path):
    database = Database(Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'teams.db'}"))
    await database.create_schema()
    async with database.transaction() as session:
        main = Organization(name="Main", slug="main")
        other = Organization(name="Other", slug="other")
        users = {
            name: User(email=f"{name}@example.test", password_hash="unused")
            for name in ("owner", "manager", "member", "outsider", "root")
        }
        session.add_all([main, other, *users.values()])
        await session.flush()
        web = Project(organization_id=main.id, slug="web", name="Web")
        foreign = Project(organization_id=other.id, slug="web", name="Foreign")
        public = Project(organization_id=main.id, slug="public", name="Public")
        foreign_team = Team(organization_id=other.id, slug="foreign", name="Foreign")
        session.add_all([web, foreign, public, foreign_team])
        session.add_all(
            [
                Membership(organization_id=main.id, user_id=users[name].id, role=name)
                for name in ("owner", "manager", "member")
            ]
        )
        session.add_all(
            [
                Membership(organization_id=other.id, user_id=users["member"].id, role="member"),
                Membership(organization_id=other.id, user_id=users["outsider"].id, role="member"),
            ]
        )
        await session.flush()
        session.add(TeamMember(team_id=foreign_team.id, user_id=users["member"].id))
        issue = Issue(
            project_id=web.id,
            short_id=1,
            title="Test issue",
            culprit="",
            level="error",
            platform="other",
            type="error",
            meta={},
            first_seen=datetime.now(UTC),
            last_seen=datetime.now(UTC),
        )
        session.add(issue)
        await session.flush()

    def as_user(name: str) -> AuthenticatedUser:
        person = users[name.removesuffix("-read")]
        scopes = ["org:read", "project:read"] if name.endswith("-read") else ["*"]
        return AuthenticatedUser(person.id, person.email, name == "root", 1, scopes)

    class TeamTestProvider(Provider):
        @provide(scope=Scope.REQUEST)
        def current_user(self, request: Request) -> AuthenticatedUser:
            return as_user(request.headers["x-user"])

        @provide(scope=Scope.APP)
        def service(self) -> TeamsService:
            return TeamsService(database)

    app = FastAPI()
    install_errors(app)
    app.include_router(router, prefix="/api/0")
    container = make_async_container(FastapiProvider(), TeamTestProvider())
    setup_dishka(container, app)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            client.headers["x-user"] = "manager"
            yield client, database, as_user, issue, foreign_team, web, public, foreign
    finally:
        await container.close()
        await database.dispose()


async def test_team_management_prevents_self_escalation_and_cross_org_links(teams_api):
    client, _, as_user, *_ = teams_api
    body = {"slug": "backend", "name": "Backend"}
    member = {"x-user": "member"}
    assert (await client.post(ORG, json=body, headers=member)).status_code == 403
    assert (
        await client.post(ORG, json=body, headers={"x-user": "manager-read"})
    ).status_code == 403
    created = await client.post(ORG, json=body)
    assert created.status_code == 201
    assert (await client.post(ORG, json=body)).status_code == 409
    assert (await client.get(ORG, headers=member)).json() == [created.json()]
    assert (await client.get(TEAM, headers=member)).json() == created.json()

    member_id = as_user("member").id
    membership_url = f"{TEAM}members/{member_id}/"
    assert (await client.put(membership_url, headers=member)).status_code == 403
    assert (await client.put(PROJECT + "teams/backend/", headers=member)).status_code == 403
    assert (
        await client.put(PROJECT + "privacy/", json={"is_private": True}, headers=member)
    ).status_code == 403
    assert (await client.put(PROJECT + "teams/foreign/")).status_code == 404
    assert (await client.put(f"{TEAM}members/{as_user('outsider').id}/")).status_code == 404
    assert (await client.put(membership_url)).status_code == 204
    assert (await client.put(membership_url)).status_code == 204
    assert (await client.get(TEAM + "members/")).json() == [
        {"id": member_id, "email": "member@example.test"}
    ]
    assert (await client.delete(membership_url)).status_code == 204
    assert (await client.get(TEAM + "members/")).json() == []

    renamed = await client.put(TEAM, json={"slug": "platform", "name": "Platform"})
    assert renamed.status_code == 200
    assert renamed.json() == {**created.json(), "slug": "platform", "name": "Platform"}
    assert (await client.get(TEAM)).status_code == 404
    assert (
        await client.delete("/api/0/teams/main/platform/", headers={"x-user": "owner"})
    ).status_code == 204
    assert (await client.get(ORG)).json() == []


@pytest.mark.parametrize("remove", ["detach", "delete"])
async def test_private_project_stays_closed_after_last_team_is_removed(teams_api, remove):
    client, database, as_user, issue, foreign_team, web, public, foreign = teams_api
    member = {"x-user": "member"}
    assert (await client.get(PROJECT + "teams/", headers=member)).json() == {
        "is_private": False,
        "teams": [],
    }
    assert (await client.post(ORG, json={"slug": "backend", "name": "Backend"})).status_code == 201
    assert (await client.put(PROJECT + "teams/backend/")).status_code == 204
    assert (await client.get(PROJECT + "teams/", headers=member)).status_code == 404
    assert (await client.get(PROJECT + "teams/", headers={"x-user": "outsider"})).status_code == 403
    assert (await client.get(PROJECT + "teams/", headers={"x-user": "root"})).status_code == 200

    async with database.transaction() as session:
        # Even a preexisting invalid cross-org link must not grant access.
        session.add(ProjectTeam(project_id=web.id, team_id=foreign_team.id))
    async with database.session() as session:
        manager = as_user("manager")
        assert set(await session.scalars(visible_projects(manager.id))) == {public.id, web.id}
        member_user = as_user("member")
        assert set(await session.scalars(visible_projects(member_user.id))) == {
            public.id,
            foreign.id,
        }
        with pytest.raises(DomainError) as denied:
            await IssueAccess(session).require(member_user, issue.id)
        assert denied.value.status == 404

    assert (await client.put(f"{TEAM}members/{as_user('member').id}/")).status_code == 204
    async with database.session() as session:
        member_user = as_user("member")
        assert (await ProjectAccess(session).require(member_user, "main", str(web.id))).id == web.id
        assert (await IssueAccess(session).require(member_user, issue.id)).issue.id == issue.id
        assert set(await session.scalars(visible_projects(member_user.id))) == {
            public.id,
            web.id,
            foreign.id,
        }

    url = PROJECT + "teams/backend/" if remove == "detach" else TEAM
    assert (await client.delete(url, headers={"x-user": "owner"})).status_code == 204
    assert (await client.get(PROJECT + "teams/")).json() == {"is_private": True, "teams": []}
    assert (await client.get(PROJECT + "teams/", headers=member)).status_code == 404
    assert (
        await client.put(PROJECT + "privacy/", json={"is_private": False}, headers=member)
    ).status_code == 403
    assert (await client.put(PROJECT + "privacy/", json={"is_private": "false"})).status_code == 422
    assert (await client.put(PROJECT + "privacy/", json={"is_private": False})).status_code == 200
    assert (await client.get(PROJECT + "teams/", headers=member)).json() == {
        "is_private": False,
        "teams": [],
    }


async def test_org_member_removal_does_not_restore_team_access_on_rejoin(teams_api):
    client, database, as_user, _, foreign_team, web, _, _ = teams_api
    member_id = as_user("member").id
    await client.post(ORG, json={"slug": "backend", "name": "Backend"})
    await client.put(f"{TEAM}members/{member_id}/")
    await client.put(PROJECT + "teams/backend/")

    organizations = OrganizationService(database)
    await organizations.delete_member(as_user("owner"), "main", member_id)
    async with database.transaction() as session:
        rows = list(
            await session.scalars(select(TeamMember.team_id).where(TeamMember.user_id == member_id))
        )
        assert rows == [foreign_team.id]
        session.add(
            Membership(organization_id=web.organization_id, user_id=member_id, role="member")
        )
    assert (await client.get(PROJECT + "teams/", headers={"x-user": "member"})).status_code == 404


async def test_project_can_be_made_private_without_a_team(teams_api):
    client, _, _, *_ = teams_api
    closed = await client.put(PROJECT + "privacy/", json={"is_private": True})
    assert closed.status_code == 200
    assert closed.json() == {"is_private": True, "teams": []}
    assert (await client.get(PROJECT + "teams/", headers={"x-user": "member"})).status_code == 404
    assert (
        await client.get(PROJECT + "teams/", headers={"x-user": "owner"})
    ).json() == closed.json()
