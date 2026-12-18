from uuid import uuid4

import httpx
import pytest
from dishka import Provider, Scope, from_context, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI, Request
from sqlalchemy import select

from erivo.api.errors import DomainError
from erivo.core.db import Base, Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.identity.controller import router as auth_router
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.identity.service import IdentityService
from erivo.domains.organizations.models import Membership, Organization, Team, TeamMember
from erivo.domains.scim.controller import SCIM_MEDIA, router
from erivo.domains.scim.protocol import ERROR, LIST, PATCH, USER
from erivo.domains.scim.service import ScimService

ORG = "organizations/acme/scim"
USERS = f"{ORG}/v2/Users"
GROUPS = f"{ORG}/v2/Groups"


class ScimProvider(Provider):
    database = from_context(Database, scope=Scope.APP)
    identity = from_context(IdentityService, scope=Scope.APP)
    scim = provide(ScimService, scope=Scope.APP)

    @provide(scope=Scope.REQUEST)
    async def current_user(self, request: Request, identity: IdentityService) -> AuthenticatedUser:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise DomainError(401, "unauthorized", "Bearer token required")
        return await identity.authenticate(header[7:].strip())


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def scim(tmp_path):
    settings = Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/scim.db", VALKEY_URL="")
    database = Database(settings)
    redis = create_valkey(settings.VALKEY_URL)
    identity = IdentityService(database, redis, settings)
    container = make_async_container(
        ScimProvider(), FastapiProvider(), context={Database: database, IdentityService: identity}
    )
    app = FastAPI()
    app.include_router(auth_router, prefix="/api/0")
    app.include_router(router, prefix="/api/0")
    setup_dishka(container, app)
    async with database.engine.begin() as conn:
        tables = [
            Base.metadata.tables[name]
            for name in (
                "users",
                "api_tokens",
                "authenticators",
                "organizations",
                "memberships",
                "invitations",
                "teams",
                "team_members",
                "scim_users",
                "scim_groups",
                "scim_group_members",
            )
        ]
        await conn.run_sync(lambda conn: Base.metadata.create_all(conn, tables=tables))
    async with database.transaction() as session:
        organization = Organization(id=1, name="Acme", slug="acme")
        second = Organization(id=2, name="Other", slug="other")
        owner = User(id=1, email="owner@example.com", password_hash="unused")
        member = User(id=2, email="victim@example.com", password_hash="unused")
        manager = User(id=3, email="manager@example.com", password_hash="unused")
        outsider = User(id=4, email="other@example.com", password_hash="unused", is_superuser=True)
        session.add_all([organization, second, owner, member, manager, outsider])
        await session.flush()
        session.add_all(
            [
                Membership(organization_id=1, user_id=1, role="owner"),
                Membership(organization_id=2, user_id=1, role="owner"),
                Membership(organization_id=1, user_id=2, role="member"),
                Membership(organization_id=2, user_id=2, role="member"),
                Membership(organization_id=1, user_id=3, role="manager"),
            ]
        )
    tokens = {}
    for key, uid, scopes in [
        ("owner", 1, ["*"]),
        ("read", 1, ["scim:read:1"]),
        ("write", 1, ["scim:write:1"]),
        ("other", 1, ["scim:write:2"]),
        ("manager", 3, ["scim:write:1"]),
        ("superuser", 4, ["scim:write:1"]),
    ]:
        tokens[key] = bearer((await identity.issue_token(uid, key, scopes)).token)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/0/"
        ) as client:
            yield client, database, tokens
    finally:
        await container.close()
        await redis.aclose()
        await database.dispose()


async def provision(client, headers, path, body):
    response = await client.post(path, headers={**headers, "Content-Type": SCIM_MEDIA}, json=body)
    assert response.status_code == 201, response.text
    assert response.headers["content-type"] == SCIM_MEDIA
    assert response.headers["location"] == response.json()["meta"]["location"]
    return response.json()["id"]


async def patch(client, token, resource, *operations):
    return await client.patch(
        resource, headers=token, json={"schemas": [PATCH], "Operations": operations}
    )


async def test_scim_token_is_tenant_bound_and_requires_real_owner(scim):
    client, _, tokens = scim
    response = await client.get(USERS)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["schemas"] == [ERROR]
    for token in ("owner", "other", "manager", "superuser"):
        response = await client.get(USERS, headers=tokens[token])
        assert response.status_code == 403
        assert response.json()["status"] == "403"
    assert (
        await client.post(USERS, headers=tokens["read"], json={"userName": "test"})
    ).status_code == 403
    assert (await client.get(USERS, headers=tokens["read"])).status_code == 200
    assert (await client.get(USERS.replace("acme", "1"), headers=tokens["read"])).status_code == 200
    response = await client.post(
        "auth/tokens/", headers=tokens["owner"], json={"name": "IDP", "scopes": ["scim:write:1"]}
    )
    assert response.status_code == 201
    assert (await client.get(USERS, headers=bearer(response.json()["token"]))).status_code == 200
    assert (
        await client.delete(f"auth/tokens/{response.json()['id']}/", headers=tokens["owner"])
    ).status_code == 204
    assert (await client.get(USERS, headers=bearer(response.json()["token"]))).status_code == 401


async def test_scim_discovery_pagination_and_filters(scim):
    client, _, tokens = scim
    write, read = tokens["write"], tokens["read"]
    cfg = await client.get(f"{ORG}/v2/ServiceProviderConfig", headers=read)
    assert cfg.json()["filter"] == {"maxResults": 100, "supported": True}
    assert (await client.get(f"{ORG}/v2/ResourceTypes/User", headers=read)).json()[
        "endpoint"
    ] == "/Users"
    assert (await client.get(f"{ORG}/v2/Schemas/{USER}", headers=read)).json()["name"] == "User"
    first_id = await provision(
        client, write, USERS, {"userName": '\u0391lice "a"', "externalId": "One"}
    )
    second_id = await provision(client, write, USERS, {"username": "bob", "active": False})
    duplicate = await client.post(USERS, headers=write, json={"userName": '\u03b1LICE "A"'})
    assert duplicate.status_code == 409 and duplicate.json()["scimType"] == "uniqueness"
    for index, expected in enumerate(sorted([first_id, second_id]), 1):
        page = await client.get(USERS, headers=read, params={"startIndex": index, "count": 1})
        assert page.json()["totalResults"] == 2
        assert page.json()["startIndex"] == index
        assert page.json()["itemsPerPage"] == 1
        assert page.json()["Resources"][0]["id"] == expected
    page = await client.get(USERS, headers=read, params={"startIndex": 0, "count": 0})
    assert page.json() == {
        "schemas": [LIST],
        "totalResults": 2,
        "startIndex": 1,
        "itemsPerPage": 0,
        "Resources": [],
    }
    for expression, expected in [
        (r'UserName EQ "\u03b1lice \"A\""', first_id),
        ('externalId eq "One"', first_id),
        ("active eq false", second_id),
        (f'id eq "{second_id}"', second_id),
    ]:
        page = await client.get(
            USERS, headers=read, params={"filter": expression, "attributes": "userName"}
        )
        assert page.status_code == 200, page.text
        resource = page.json()["Resources"][0]
        assert resource["id"] == expected
        assert set(resource) == {"id", "schemas", "userName"}
    invalid = await client.get(USERS, headers=read, params={"filter": 'userName co "x"'})
    assert invalid.status_code == 400 and invalid.json()["scimType"] == "invalidFilter"
    assert (await client.get(f"{USERS}/missing", headers=read)).status_code == 404
    assert (
        await client.get(f"{USERS.replace('acme', 'other')}/{first_id}", headers=tokens["other"])
    ).status_code == 404


async def test_scim_links_explicitly_and_deprovisions_only_organization(scim):
    client, db, tokens = scim
    write = tokens["write"]
    user_id = await provision(
        client,
        write,
        USERS,
        {
            "userName": "victim@example.com",
            "emails": [{"value": "victim@example.com"}],
            "roles": [{"value": "owner"}],
        },
    )
    group_id = await provision(
        client, write, GROUPS, {"displayName": "Dev", "members": [{"value": user_id}]}
    )
    link = f"{ORG}/users/{user_id}/link/"
    async with db.session() as session:
        assert (await session.scalars(select(TeamMember))).all() == []
    assert (await client.put(link, headers=write, json={"user_id": 2})).status_code == 403
    for privileged_id in [1, 3, 4]:
        response = await client.put(link, headers=tokens["owner"], json={"user_id": privileged_id})
        assert response.status_code == 403
    assert (await client.put(link, headers=tokens["owner"], json={"user_id": 2})).status_code == 204
    async with db.transaction() as session:
        manual = Team(organization_id=1, slug="manual", name="Manual")
        other = Team(organization_id=2, slug="dev", name="Other dev")
        session.add_all([manual, other])
        await session.flush()
        session.add_all(
            [TeamMember(team_id=manual.id, user_id=2), TeamMember(team_id=other.id, user_id=2)]
        )
        other_team_id = other.id
    result = await patch(
        client, write, f"{USERS}/{user_id}", {"op": "Replace", "value": {"active": "False"}}
    )
    assert result.status_code == 200 and result.json()["active"] is False
    async with db.session() as session:
        assert await session.get(Membership, (1, 2)) is None
        assert await session.get(Membership, (2, 2)) is not None
        assert (await session.get(User, 2)).is_active
        assert [
            (row.team_id, row.user_id) for row in await session.scalars(select(TeamMember))
        ] == [(other_team_id, 2)]
    group = await client.get(f"{GROUPS}/{group_id}", headers=write)
    assert group.json()["members"] == []
    result = await patch(
        client, write, f"{USERS}/{user_id}", {"op": "replace", "path": "active", "value": True}
    )
    assert result.status_code == 200 and result.json()["active"] is True
    async with db.session() as session:
        assert (await session.get(Membership, (1, 2))).role == "member"
        assert len((await session.scalars(select(TeamMember))).all()) == 1
    assert (await client.delete(f"{USERS}/{user_id}", headers=write)).status_code == 204
    async with db.session() as session:
        assert await session.get(Membership, (1, 2)) is None
        assert await session.get(User, 2) is not None


async def test_scim_group_patch_is_atomic_and_never_adopts_manual_team(scim):
    client, db, tokens = scim
    write = tokens["write"]
    first = await provision(client, write, USERS, {"userName": "first"})
    second = await provision(client, write, USERS, {"userName": "second"})
    foreign = await provision(
        client, tokens["other"], USERS.replace("acme", "other"), {"userName": "foreign"}
    )
    async with db.transaction() as session:
        session.add(Team(organization_id=1, slug="original", name="Same name"))
    group = await provision(
        client, write, GROUPS, {"displayName": "Same name", "members": [{"value": first}]}
    )
    detail = f"{GROUPS}/{group}"
    response = await patch(
        client,
        write,
        detail,
        {"op": "replace", "path": "displayName", "value": "New"},
        {"op": "add", "path": "members", "value": [{"value": foreign}]},
    )
    assert response.status_code == 400
    assert (await client.get(detail, headers=write)).json()["displayName"] == "Same name"
    response = await patch(
        client,
        write,
        detail,
        {"op": "add", "path": "members", "value": [{"value": second}, {"value": second}]},
        {"op": "remove", "path": f'members[value eq "{first}"]'},
    )
    assert response.status_code == 200
    assert [member["value"] for member in response.json()["members"]] == [second]
    assert response.json()["members"][0]["$ref"].endswith(f"/Users/{second}")
    for expression in ['displayName eq "same NAME"', f'members.value eq "{second}"']:
        result = await client.get(
            GROUPS, headers=write, params={"filter": expression, "excludedAttributes": "members"}
        )
        assert result.json()["totalResults"] == 1
        assert "members" not in result.json()["Resources"][0]
    response = await client.put(
        detail, headers=write, json={"displayName": "Changed", "members": []}
    )
    assert response.status_code == 200 and response.json()["members"] == []
    assert (await client.delete(detail, headers=write)).status_code == 204
    async with db.session() as session:
        assert [(row.slug, row.name) for row in await session.scalars(select(Team))] == [
            ("original", "Same name")
        ]
    assert (await client.get(f"{GROUPS}/{uuid4()}", headers=write)).status_code == 404


async def test_scim_cannot_deprovision_a_linked_member_promoted_to_manager(scim):
    client, db, tokens = scim
    write, owner = tokens["write"], tokens["owner"]
    target = await provision(client, write, USERS, {"userName": "test"})
    detail = f"{USERS}/{target}"
    link = f"{ORG}/users/{target}/link/"
    assert (await client.put(link, headers=owner, json={"user_id": 2})).status_code == 204
    async with db.transaction() as session:
        (await session.get(Membership, (1, 2))).role = "manager"
    assert (await client.delete(detail, headers=write)).status_code == 403
    response = await patch(
        client, write, detail, {"op": "replace", "path": "active", "value": False}
    )
    assert response.status_code == 403
    response = await client.get(detail, headers=write)
    assert response.json()["active"] is True
    async with db.session() as session:
        assert (await session.get(Membership, (1, 2))).role == "manager"


async def test_scim_user_updates_do_not_reactivate_or_change_account(scim):
    client, db, tokens = scim
    write = tokens["write"]
    user_id = await provision(client, write, USERS, {"userName": "original", "active": False})
    detail = f"{USERS}/{user_id}"
    updated = await client.put(detail, headers=write, json={"userName": "victim@example.com"})
    assert updated.status_code == 200 and updated.json()["active"] is False
    updated = await patch(
        client,
        write,
        detail,
        {"op": "replace", "path": "name.givenName", "value": "Directory"},
        {"op": "replace", "path": "emails", "value": [{"value": "someone@example.com"}]},
    )
    assert updated.json()["name"] == {"givenName": "Directory"}
    assert updated.json()["emails"] == [{"value": "someone@example.com"}]
    updated = await patch(
        client,
        write,
        detail,
        {"op": "add", "path": "emails", "value": [{"value": "second@example.com"}]},
    )
    assert updated.json()["emails"] == [
        {"value": "someone@example.com"},
        {"value": "second@example.com"},
    ]
    malformed = await client.post(USERS, headers=write, json={"userName": "\u0000"})
    assert malformed.status_code == 400 and malformed.json()["scimType"] == "invalidSyntax"
    oversized = await client.post(USERS, headers=write, json={"userName": "a" * 262145})
    assert oversized.status_code == 413
    async with db.session() as session:
        account = await session.get(User, 2)
        assert account.email == "victim@example.com" and account.is_active
