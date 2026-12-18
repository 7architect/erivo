from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI, Request
from sqlalchemy import event, select

from erivo.api.errors import install_errors
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.schemas import Action, RuleIn
from erivo.domains.alerts.service import AlertService
from erivo.domains.audit.controller import router
from erivo.domains.audit.models import AuditEntry, AuditEvent
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.audit.service import AuditService
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.organizations.models import Membership, Organization, Team
from erivo.domains.organizations.service import OrganizationService
from erivo.domains.projects.service import ProjectService
from erivo.domains.teams.service import TeamsService

AUDIT_URL = "/api/0/organizations/main/audit-logs/"


@pytest.fixture
async def audit_db(tmp_path):
    settings = Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'audit.db'}")
    database = Database(settings)
    await database.create_schema()
    async with database.transaction() as session:
        main = Organization(name="Main", slug="main")
        other = Organization(name="Other", slug="other")
        people = {
            name: User(email=f"{name}@example.test", password_hash="fake")
            for name in ("owner", "manager", "member", "outsider")
        }
        session.add_all([main, other, *people.values()])
        await session.flush()
        session.add_all(
            [
                Membership(organization_id=main.id, user_id=people[name].id, role=name)
                for name in ("owner", "manager", "member")
            ]
        )
        session.add(
            Membership(organization_id=other.id, user_id=people["outsider"].id, role="owner")
        )
    users = {
        name: AuthenticatedUser(person.id, person.email, False, 1, ["*"])
        for name, person in people.items()
    }
    users["read-scope"] = AuthenticatedUser(users["owner"].id, "fake", False, 2, ["org:read"])
    try:
        yield database, settings, main.id, other.id, users
    finally:
        await database.dispose()


async def test_audit_api_access_filters_pagination_and_tenant_isolation(audit_db) -> None:
    database, _, main_id, other_id, users = audit_db
    async with database.transaction() as session:
        repository = AuditRepository(session)
        repository.record(users["owner"], main_id, AuditEvent.TEAM_CREATED, 101)
        repository.record(users["owner"], main_id, AuditEvent.TEAM_UPDATED, 101)
        repository.record(users["outsider"], other_id, AuditEvent.TEAM_CREATED, 202)
        repository.record(users["manager"], main_id, AuditEvent.TEAM_CREATED, 303)
        previous_day = datetime.now(UTC) - timedelta(days=1)
        session.add(
            AuditEntry(
                organization_id=main_id,
                actor_id=users["owner"].id,
                event=AuditEvent.TEAM_CREATED.value,
                target_id=404,
                created_at=previous_day,
                detail={},
            )
        )

    class TestProvider(Provider):
        @provide(scope=Scope.REQUEST)
        def current_user(self, request: Request) -> AuthenticatedUser:
            return users[request.headers["x-user"]]

        @provide(scope=Scope.APP)
        def service(self) -> AuditService:
            return AuditService(database)

    app = FastAPI()
    install_errors(app)
    app.include_router(router, prefix="/api/0")
    container = make_async_container(FastapiProvider(), TestProvider())
    setup_dishka(container, app)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for user in ("member", "outsider", "read-scope"):
                assert (await client.get(AUDIT_URL, headers={"x-user": user})).status_code == 403
            client.headers["x-user"] = "manager"
            query = {
                "event": "team.created",
                "start": (previous_day + timedelta(hours=12)).isoformat(),
                "limit": "1",
            }
            first = await client.get(AUDIT_URL, params=query)
            assert first.status_code == 200
            assert [row["target_id"] for row in first.json()["rows"]] == [303]
            assert "team.created" in first.json()["options"]
            second = await client.get(first.links["next"]["url"])
            assert [row["target_id"] for row in second.json()["rows"]] == [101]
            back = await client.get(second.links["previous"]["url"])
            assert back.json() == first.json()
            filtered = await client.get(
                AUDIT_URL, params={**query, "actor": str(users["owner"].id)}
            )
            assert filtered.json()["rows"][0]["target_id"] == 101
            assert filtered.json()["rows"][0]["created_at"].endswith("Z")
            assert (await client.get(AUDIT_URL, params={"cursor": "!"})).status_code == 400
            assert (await client.get(AUDIT_URL, params={"start": "2026-01-01"})).status_code == 422
            inverted = await client.get(
                AUDIT_URL, params={"start": "2026-02-01T00:00Z", "end": "2026-01-01T00:00Z"}
            )
            assert inverted.status_code == 400
    finally:
        await container.close()


async def test_audit_admin_writes_exclude_payloads_and_noop_deletions(audit_db) -> None:
    database, settings, _, _, users = audit_db
    owner, member = users["owner"], users["member"]
    organizations = OrganizationService(database)
    teams = TeamsService(database)
    projects = ProjectService(database, AsyncMock(), Mock(), Mock())
    await organizations.update(owner, "main", name=None, settings={"password": "hidden-settings"})
    invitation, token = await organizations.invite(owner, "main", member.email, "member")
    await organizations.accept_invitation(member, token)
    await organizations.update_member(owner, "main", member.id, "manager")
    project, key = await projects.create(owner, "main", name="Web", slug="web", platform=None)
    await projects.delete_key(owner, "main", "web", key.id)
    await projects.delete_key(owner, "main", "web", key.id)
    team = await teams.create_team(owner, "main", "backend", "hidden-team-name")
    await teams.add_member(owner, "main", "backend", member.id)
    await teams.add_member(owner, "main", "backend", member.id)
    await teams.attach_team(owner, "main", "web", "backend")
    await teams.detach_team(owner, "main", "web", "backend")
    await teams.set_private(owner, "main", "web", False)
    await teams.delete_team(owner, "main", "backend")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200))
    ) as http:
        alerts = AlertService(database, AsyncMock(), settings, http, SecretBox(settings.SECRET_KEY))
        body = RuleIn(
            name="hidden-alert",
            kind="new_issue",
            actions=[Action(type="telegram", chat_id="123", token="hidden-bot-token")],
        )
        rule = await alerts.create_rule(owner, "main", "web", body)
        await alerts.update_rule(owner, "main", "web", rule.id, body)
        await alerts.delete_rule(owner, "main", "web", rule.id)
        await alerts.delete_rule(owner, "main", "web", rule.id)
    await organizations.delete_member(owner, "main", member.id)
    await organizations.delete_member(owner, "main", member.id)
    await projects.delete(owner, "main", "web")

    log, _, _ = await AuditService(database).list_entries(owner, "main")
    rows = {row.event: row for row in log.rows}
    assert len(log.rows) == 19
    assert rows[AuditEvent.PROJECT_DELETED].project_id == project.id
    assert rows[AuditEvent.MEMBER_INVITED].target_id == invitation.id
    assert rows[AuditEvent.INVITATION_ACCEPTED].actor_id == member.id
    assert rows[AuditEvent.MEMBER_ROLE_UPDATED].detail.role == "manager"
    assert rows[AuditEvent.TEAM_MEMBER_ADDED].target_id == team.id
    assert rows[AuditEvent.TEAM_MEMBER_ADDED].detail.member_id == member.id
    assert {
        row.detail.is_private for row in log.rows if row.event == "project.privacy_updated"
    } == {
        True,
        False,
    }
    async with database.session() as session:
        stored = repr([entry.detail for entry in await session.scalars(select(AuditEntry))])
    for secret in ("hidden-", key.public_key, token, invitation.token_hash, member.email):
        assert secret not in log.model_dump_json()
        assert secret not in stored


async def test_audit_insert_failure_rolls_back_business_write(audit_db) -> None:
    database, _, _, _, users = audit_db

    def reject_entry(*_args) -> None:
        raise RuntimeError("audit unavailable")

    event.listen(AuditEntry, "before_insert", reject_entry)
    try:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            await TeamsService(database).create_team(users["owner"], "main", "rollback", "Rollback")
    finally:
        event.remove(AuditEntry, "before_insert", reject_entry)
    async with database.session() as session:
        assert await session.scalar(select(Team).where(Team.slug == "rollback")) is None
        assert await session.scalar(select(AuditEntry.id)) is None
