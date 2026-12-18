import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from erivo.api.errors import DomainError, forbidden, not_found
from erivo.core.db import Database
from erivo.domains.audit.models import AuditEvent, AuditField
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.identity.service import digest
from erivo.domains.organizations.access import OrganizationAccess, OrganizationAccessInfo
from erivo.domains.organizations.models import Invitation, Membership, Organization
from erivo.domains.organizations.repository import OrganizationRepository


class OrganizationService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_organizations(self, user: AuthenticatedUser) -> list[Organization]:
        async with self._database.session() as session:
            return await OrganizationRepository(session).list_for_user(
                user.id,
                is_superuser=user.is_superuser,
            )

    async def create(self, user: AuthenticatedUser, name: str, slug: str) -> Organization:
        async with self._database.transaction() as session:
            repository = OrganizationRepository(session)
            organization = await repository.create(name, slug)
            await repository.add_member(organization.id, user.id, "owner")
            AuditRepository(session).record(
                user, organization.id, AuditEvent.ORGANIZATION_CREATED, organization.id
            )
            return organization

    async def get(self, user: AuthenticatedUser, reference: str) -> OrganizationAccessInfo:
        async with self._database.session() as session:
            return await OrganizationAccess(session).require(user, reference)

    async def update(
        self,
        user: AuthenticatedUser,
        reference: str,
        *,
        name: str | None,
        settings: dict[str, Any] | None,
    ) -> Organization:
        async with self._database.transaction() as session:
            access = await OrganizationAccess(session).require(user, reference, write=True)
            organization = await OrganizationRepository(session).update(
                access.organization.id,
                name=name,
                settings=settings,
            )
            if organization is None:
                raise not_found()
            fields = tuple(
                field
                for field, supplied in (
                    (AuditField.NAME, name is not None),
                    (AuditField.SETTINGS, settings is not None),
                )
                if supplied
            )
            if fields:
                AuditRepository(session).record(
                    user,
                    organization.id,
                    AuditEvent.ORGANIZATION_UPDATED,
                    organization.id,
                    fields=fields,
                )
            return organization

    async def members(self, user: AuthenticatedUser, reference: str) -> list[tuple[User, str]]:
        async with self._database.session() as session:
            access = await OrganizationAccess(session).require(user, reference)
            return await OrganizationRepository(session).members(access.organization.id)

    async def invite(
        self,
        user: AuthenticatedUser,
        reference: str,
        email: str,
        role: str,
    ) -> tuple[Invitation, str]:
        token = secrets.token_urlsafe(32)
        async with self._database.transaction() as session:
            repository = OrganizationRepository(session)
            await repository.lock_by_ref(reference)
            access = await OrganizationAccess(session).require(user, reference, owner=True)
            email = email.lower()
            if await repository.has_inactive_scim_link(access.organization.id, email):
                raise DomainError(409, "conflict", "Account is inactive in the SCIM directory")
            invitation = await repository.upsert_invitation(
                organization_id=access.organization.id,
                email=email,
                role=role,
                token_hash=digest(token),
                expires_at=datetime.now(UTC) + timedelta(days=7),
            )
            AuditRepository(session).record(
                user,
                invitation.organization_id,
                AuditEvent.MEMBER_INVITED,
                invitation.id,
                role=invitation.role,
            )
            return invitation, token

    async def accept_invitation(self, user: AuthenticatedUser, token: str) -> None:
        async with self._database.transaction() as session:
            repository = OrganizationRepository(session)
            invitation = await repository.accept_invitation(digest(token), user.email)
            if invitation is None:
                raise not_found()
            await repository.add_member(
                invitation.organization_id,
                user.id,
                invitation.role,
            )
            AuditRepository(session).record(
                user,
                invitation.organization_id,
                AuditEvent.INVITATION_ACCEPTED,
                invitation.id,
                member_id=user.id,
            )

    async def update_member(
        self,
        user: AuthenticatedUser,
        reference: str,
        member_id: int,
        role: str,
    ) -> Membership:
        async with self._database.transaction() as session:
            repository = OrganizationRepository(session)
            await repository.lock_by_ref(reference)
            access = await OrganizationAccess(session).require(user, reference, owner=True)
            membership = await repository.update_member_role(
                access.organization.id,
                member_id,
                role,
            )
            if membership is None:
                raise forbidden()
            AuditRepository(session).record(
                user,
                access.organization.id,
                AuditEvent.MEMBER_ROLE_UPDATED,
                member_id,
                role=membership.role,
            )
            return membership

    async def delete_member(
        self,
        user: AuthenticatedUser,
        reference: str,
        member_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            repository = OrganizationRepository(session)
            await repository.lock_by_ref(reference)
            access = await OrganizationAccess(session).require(user, reference, owner=True)
            if await repository.delete_member(access.organization.id, member_id):
                AuditRepository(session).record(
                    user, access.organization.id, AuditEvent.MEMBER_REMOVED, member_id
                )
