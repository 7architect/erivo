import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from erivo.api.errors import DomainError
from erivo.core.db import Base, Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.identity.service import digest
from erivo.domains.organizations.models import Invitation, Membership, Organization
from erivo.domains.organizations.repository import OrganizationRepository
from erivo.domains.organizations.service import OrganizationService
from erivo.domains.scim.models import ScimUser
from erivo.domains.scim.protocol import PATCH
from erivo.domains.scim.repository import ScimRepository
from erivo.domains.scim.service import ScimService

OWNER = AuthenticatedUser(1, "owner@example.com", False, 1, ["*"])
MEMBER = AuthenticatedUser(2, "member@example.com", False, 2, ["*"])
WRITER = AuthenticatedUser(1, OWNER.email, False, 3, ["scim:write:1"])


@pytest.fixture
async def revocation(tmp_path):
    db = Database(Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/revocation.db"))
    tables = [
        Base.metadata.tables[name]
        for name in (
            "users",
            "organizations",
            "memberships",
            "invitations",
            "audit_entries",
            "teams",
            "team_members",
            "scim_users",
            "scim_groups",
            "scim_group_members",
        )
    ]
    try:
        async with db.engine.begin() as conn:
            await conn.run_sync(lambda conn: Base.metadata.create_all(conn, tables=tables))
        async with db.transaction() as session:
            session.add_all(
                [
                    Organization(id=1, name="Acme", slug="acme"),
                    Organization(id=2, name="Other", slug="other"),
                    User(id=1, email=OWNER.email, password_hash="unused"),
                    User(id=2, email=MEMBER.email, password_hash="unused"),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    Membership(organization_id=org, user_id=user, role=role)
                    for org in (1, 2)
                    for user, role in [(1, "owner"), (2, "member")]
                ]
            )
        scim = ScimService(db)
        created = await scim.create(WRITER, "acme", "Users", {"userName": "idp-user@example.com"})
        assert created["active"] is True
        resource = UUID(str(created["id"]))
        await scim.link(OWNER, "acme", resource, MEMBER.id)
        yield db, OrganizationService(db), scim, resource
    finally:
        await db.dispose()


async def set_active(scim, resource, active):
    return await scim.update(
        WRITER,
        "acme",
        "Users",
        resource,
        {"schemas": [PATCH], "Operations": [{"op": "replace", "path": "active", "value": active}]},
        patch=True,
    )


async def test_profile_put_does_not_restore_suspended_membership(revocation):
    db, _, scim, resource = revocation
    await set_active(scim, resource, False)
    body = {"userName": "renamed@example.com"}
    updated = await scim.update(WRITER, "acme", "Users", resource, body, patch=False)
    assert updated["userName"] == body["userName"]
    assert updated["active"] is False
    async with db.session() as session:
        assert await session.get(Membership, (1, MEMBER.id)) is None
    updated = await scim.update(
        WRITER, "acme", "Users", resource, {**body, "Active": True}, patch=False
    )
    assert updated["active"] is True
    async with db.session() as session:
        assert (await session.get(Membership, (1, MEMBER.id))).role == "member"


async def test_revocation_uses_local_email_and_is_tenant_scoped(revocation):
    db, organizations, scim, resource = revocation
    _, old_token = await organizations.invite(OWNER, "acme", MEMBER.email.upper(), "manager")
    _, other_token = await organizations.invite(OWNER, "other", MEMBER.email, "member")
    unrelated, _ = await organizations.invite(OWNER, "acme", "idp-user@example.com", "member")
    await set_active(scim, resource, False)
    with pytest.raises(DomainError) as old_invite:
        await organizations.accept_invitation(MEMBER, old_token)
    assert old_invite.value.status == 404
    with pytest.raises(DomainError) as blocked:
        await organizations.invite(OWNER, "acme", MEMBER.email, "member")
    assert blocked.value.status == 409
    await organizations.accept_invitation(MEMBER, other_token)
    async with db.session() as session:
        assert await session.get(Membership, (1, MEMBER.id)) is None
        assert await session.get(Membership, (2, MEMBER.id)) is not None
        assert list(await session.scalars(select(Invitation.id))) == [unrelated.id]
    await scim.delete(WRITER, "acme", "Users", resource)
    _, new_token = await organizations.invite(OWNER, "acme", MEMBER.email, "member")
    await organizations.accept_invitation(MEMBER, new_token)
    with pytest.raises(DomainError) as replay:
        await organizations.accept_invitation(MEMBER, new_token)
    assert replay.value.status == 404


@pytest.mark.parametrize("delete", [False, True])
async def test_legacy_rejoin_is_removed_by_repeated_deprovisioning(revocation, delete):
    db, organizations, scim, resource = revocation
    await set_active(scim, resource, False)
    async with db.transaction() as session:
        # Simulate a membership and outstanding token left by the former behavior.
        repo = OrganizationRepository(session)
        await repo.add_member(1, MEMBER.id, "member")
        await repo.upsert_invitation(
            1, MEMBER.email, "manager", digest("legacy"), datetime.now(UTC) + timedelta(days=1)
        )
    with pytest.raises(DomainError) as legacy_invite:
        await organizations.accept_invitation(MEMBER, "legacy")
    assert legacy_invite.value.status == 404
    if delete:
        await scim.delete(WRITER, "acme", "Users", resource)
    else:
        await set_active(scim, resource, False)
        # Multiple retries without intervening membership must preserve the link.
        await set_active(scim, resource, False)
    async with db.session() as session:
        assert await session.get(Membership, (1, MEMBER.id)) is None
        assert await session.scalar(select(Invitation.id)) is None
        row = await session.get(ScimUser, resource)
        if delete:
            assert row is None
        else:
            assert row is not None and row.user_id == MEMBER.id and not row.active


async def test_scim_unlinks_a_previously_removed_member_but_revokes_pending_invite(revocation):
    db, organizations, scim, resource = revocation
    _, token = await organizations.invite(OWNER, "acme", MEMBER.email, "member")
    await organizations.delete_member(OWNER, "acme", MEMBER.id)
    await set_active(scim, resource, False)
    await set_active(scim, resource, True)
    async with db.session() as session:
        assert await session.get(Membership, (1, MEMBER.id)) is None
        assert (await session.get(ScimUser, resource)).user_id is None
    with pytest.raises(DomainError) as revoked:
        await organizations.accept_invitation(MEMBER, token)
    assert revoked.value.status == 404


async def test_deactivation_rolls_back_invitation_and_membership_together(revocation, monkeypatch):
    db, organizations, scim, resource = revocation
    _, token = await organizations.invite(OWNER, "acme", MEMBER.email, "manager")

    async def fail(*args):
        raise RuntimeError("write failed")

    monkeypatch.setattr(ScimRepository, "remove_assignments", fail)
    with pytest.raises(RuntimeError, match="write failed"):
        await set_active(scim, resource, False)
    async with db.session() as session:
        assert (await session.get(Membership, (1, MEMBER.id))).role == "member"
        assert (await session.get(ScimUser, resource)).active
    await organizations.accept_invitation(MEMBER, token)


async def test_acceptance_waits_for_scim_deactivation(revocation, monkeypatch):
    db, organizations, scim, resource = revocation
    _, token = await organizations.invite(OWNER, "acme", MEMBER.email, "manager")
    revoked = asyncio.Event()
    accept_started = asyncio.Event()
    release = asyncio.Event()
    original_revoke = OrganizationRepository.revoke_invitations
    original_accept = OrganizationRepository.accept_invitation

    async def hold_after_revoking(self, *args):
        await original_revoke(self, *args)
        revoked.set()
        await release.wait()

    async def accept(self, *args):
        accept_started.set()
        return await original_accept(self, *args)

    monkeypatch.setattr(OrganizationRepository, "revoke_invitations", hold_after_revoking)
    monkeypatch.setattr(OrganizationRepository, "accept_invitation", accept)

    async def reject_old_invite():
        with pytest.raises(DomainError) as rejected:
            await organizations.accept_invitation(MEMBER, token)
        assert rejected.value.status == 404

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        tasks.create_task(set_active(scim, resource, False))
        await revoked.wait()
        accepting = tasks.create_task(reject_old_invite())
        await accept_started.wait()
        try:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(accepting), 0.1)
        finally:
            release.set()
    async with db.session() as session:
        assert await session.get(Membership, (1, MEMBER.id)) is None
