from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.organizations.models import Membership
from erivo.domains.organizations.repository import OrganizationRepository
from erivo.domains.scim.models import ScimGroup, ScimGroupMember, ScimUser
from erivo.domains.scim.protocol import (
    GROUP,
    MAX_MEMBERS,
    PATCH,
    USER,
    EqualityFilter,
    GroupInput,
    PatchInput,
    Resource,
    ScimError,
    UserInput,
    apply_group_patch,
    apply_user_patch,
    canonical_fields,
    invalid,
    validate_schema,
    wire_fields,
)
from erivo.domains.scim.repository import Row, ScimRepository
from erivo.domains.teams.repository import TeamsRepository


class ScimService:
    def __init__(self, database: Database) -> None:
        self._database = database

    @asynccontextmanager
    async def _directory(
        self, user: AuthenticatedUser, org: str, *, write: bool = False, link: bool = False
    ) -> AsyncGenerator[ScimRepository]:
        context = self._database.transaction if write else self._database.session
        async with context() as session:
            organizations = OrganizationRepository(session)
            if write:
                await organizations.lock_by_ref(org)
            organization = await organizations.find_by_ref(org)
            if organization is None:
                raise ScimError(404, "Organization not found")
            scopes = {f"scim:write:{organization.id}"}
            if not write:
                scopes.add(f"scim:read:{organization.id}")
            if link:
                scopes = {"*"}
            if scopes.isdisjoint(user.scopes):
                raise ScimError(403, "SCIM scope required for this organization")
            repository = ScimRepository(session, organization.id)
            membership = await repository.membership(user.id, lock=False)
            if membership is None or membership.role != "owner":
                raise ScimError(403, "Organization owner required")
            yield repository

    async def authorize(self, user: AuthenticatedUser, org: str) -> None:
        async with self._directory(user, org):
            pass

    async def page(
        self,
        user: AuthenticatedUser,
        org: str,
        resource: Resource,
        equality: EqualityFilter | None,
        start: int,
        count: int,
        *,
        include_members: bool,
    ) -> tuple[int, list[dict[str, object]]]:
        async with self._directory(user, org) as repo:
            total, rows = await repo.page(resource, equality, start, count)
            group_ids = [row[0].id for row in rows if isinstance(row, tuple)]
            members = await repo.member_ids(group_ids) if include_members else {}
            return total, [_serialize(row, members) for row in rows]

    async def get(
        self,
        user: AuthenticatedUser,
        org: str,
        resource: Resource,
        resource_id: UUID,
        *,
        include_members: bool,
    ) -> dict[str, object]:
        async with self._directory(user, org) as repo:
            if resource == "Users":
                return _serialize(await repo.user(resource_id), {})
            group = await repo.group(resource_id)
            members = await repo.member_ids([resource_id]) if include_members else {}
            return _serialize(group, members)

    async def create(
        self, user: AuthenticatedUser, org: str, resource: Resource, body: dict[str, object]
    ) -> dict[str, object]:
        async with self._directory(user, org, write=True) as repo:
            if resource == "Users":
                data = _user_input(body)
                row = ScimUser(organization_id=repo.organization_id)
                _update_profile(row, data)
                row.active = data.active
                repo.session.add(row)
                await repo.session.flush()
                return _serialize(row, {})

            data = _group_input(body)
            group_id = uuid4()
            team = await TeamsRepository(repo.session).create_team(
                repo.organization_id, f"scim-{group_id.hex}", data.display_name
            )
            group = ScimGroup(
                id=group_id,
                organization_id=repo.organization_id,
                team_id=team.id,
                external_id=data.external_id,
            )
            repo.session.add(group)
            await repo.session.flush()
            desired = {member.value for member in data.members}
            await _set_group_members(repo, group, set(), desired)
            return _serialize((group, team), {group.id: desired})

    async def update(
        self,
        user: AuthenticatedUser,
        org: str,
        resource: Resource,
        resource_id: UUID,
        body: dict[str, object],
        *,
        patch: bool,
    ) -> dict[str, object]:
        async with self._directory(user, org, write=True) as repo:
            if resource == "Users":
                row = await repo.user(resource_id)
                if patch:
                    body_fields = _serialize(row, {})
                    # Only an explicit write to active should reconcile membership.
                    body_fields.pop("active")
                    for operation in _operations(body).Operations:
                        apply_user_patch(body_fields, operation)
                    data = _user_input(body_fields)
                else:
                    data = _user_input(body)
                if "active" in data.model_fields_set:
                    await _set_active(repo, row, data.active)
                _update_profile(row, data)
                return _serialize(row, {})

            group, team = await repo.group(resource_id)
            current = (await repo.member_ids([group.id])).get(group.id, set())
            if patch:
                fields: dict[str, object] = {
                    "displayName": team.name,
                    "externalId": group.external_id,
                }
                desired = current.copy()
                for operation in _operations(body).Operations:
                    desired = apply_group_patch(fields, desired, operation)
                data = _group_input(fields)
            else:
                data = _group_input(body)
                desired = {member.value for member in data.members}
            await _set_group_members(repo, group, current, desired)
            group.external_id = data.external_id
            team.name = data.display_name
            return _serialize((group, team), {group.id: desired})

    async def delete(
        self, user: AuthenticatedUser, org: str, resource: Resource, resource_id: UUID
    ) -> None:
        async with self._directory(user, org, write=True) as repo:
            if resource == "Users":
                row = await repo.user(resource_id)
                await _set_active(repo, row, False)
                await repo.session.delete(row)
            else:
                _, team = await repo.group(resource_id)
                await TeamsRepository(repo.session).delete_team(team)

    async def link(
        self, owner: AuthenticatedUser, org: str, resource_id: UUID, user_id: int
    ) -> None:
        async with self._directory(owner, org, write=True, link=True) as repo:
            row = await repo.user(resource_id)
            if not row.active:
                raise ScimError(409, "Cannot link an inactive SCIM User")
            if row.user_id is not None and row.user_id != user_id:
                raise ScimError(409, "SCIM User is already linked", "uniqueness")
            _, membership = await _regular_account(repo, user_id, require_active=True)
            if membership is None:
                raise ScimError(409, "Account must already be an organization member")
            row.user_id = user_id
            teams = TeamsRepository(repo.session)
            for team_id in await repo.assigned_teams(row.id):
                await teams.add_member(team_id, user_id)


def _user_input(body: dict[str, object]) -> UserInput:
    validate_schema(body, USER)
    return UserInput.model_validate(canonical_fields(body, wire_fields(UserInput)))


def _group_input(body: dict[str, object]) -> GroupInput:
    validate_schema(body, GROUP)
    return GroupInput.model_validate(canonical_fields(body, wire_fields(GroupInput)))


def _operations(body: dict[str, object]) -> PatchInput:
    validate_schema(body, PATCH)
    return PatchInput.model_validate(canonical_fields(body, ("Operations",)))


def _update_profile(row: ScimUser, data: UserInput) -> None:
    row.user_name = data.user_name
    row.username_key = data.user_name.casefold()
    row.external_id = data.external_id
    row.profile = data.model_dump(
        exclude={"user_name", "external_id", "active"}, by_alias=True, exclude_none=True
    )


async def _regular_account(
    repo: ScimRepository, user_id: int, *, require_active: bool = False
) -> tuple[User, Membership | None]:
    account = await repo.account(user_id)
    if account is None or (require_active and not account.is_active):
        raise ScimError(409, "Active account required")
    membership = await repo.membership(user_id)
    if account.is_superuser or (membership is not None and membership.role != "member"):
        raise ScimError(403, "SCIM cannot manage a privileged account")
    return account, membership


async def _set_active(repo: ScimRepository, row: ScimUser, active: bool) -> None:
    if active and row.active:
        return
    if row.user_id is not None:
        account, membership = await _regular_account(repo, row.user_id, require_active=active)
        organizations = OrganizationRepository(repo.session)
        if active and membership is None:
            await organizations.add_member(repo.organization_id, account.id, "member")
        elif not active:
            await organizations.revoke_invitations(repo.organization_id, account.email)
            if membership is not None:
                await repo.suspend_member(membership)
            elif row.active:
                # A member already removed by management must not be re-invited by SCIM.
                row.user_id = None
    if not active:
        await repo.remove_assignments(row.id)
    row.active = active


async def _set_group_members(
    repo: ScimRepository, group: ScimGroup, current: set[UUID], desired: set[UUID]
) -> None:
    if len(desired) > MAX_MEMBERS:
        raise invalid(f"A Group may have at most {MAX_MEMBERS} SCIM members")
    added, removed = desired - current, current - desired
    users = await repo.assignment_users(added | removed)
    if not added <= users.keys():
        raise invalid("Group members must refer to Users in this organization")
    teams = TeamsRepository(repo.session)
    # Across organizations, take locks on shared account rows in the same order.
    for row in sorted((users[uid] for uid in added), key=lambda row: row.user_id or 0):
        if not row.active:
            raise invalid("Cannot assign an inactive SCIM User")
        if row.user_id is not None:
            _, membership = await _regular_account(repo, row.user_id, require_active=True)
            if membership is None:
                raise ScimError(409, "Linked account is no longer an organization member")
            await teams.add_member(group.team_id, row.user_id)
        repo.session.add(ScimGroupMember(group_id=group.id, scim_user_id=row.id))
    if removed:
        for user_id in removed:
            row = users[user_id]
            if row.user_id is not None:
                await teams.remove_member(group.team_id, row.user_id)
        await repo.remove_from_group(group.id, removed)


def _serialize(row: Row, members: dict[UUID, set[UUID]]) -> dict[str, object]:
    if isinstance(row, ScimUser):
        result: dict[str, object] = {
            **row.profile,
            "schemas": [USER],
            "id": str(row.id),
            "userName": row.user_name,
            "active": row.active,
        }
        external_id = row.external_id
    else:
        group, team = row
        result = {
            "schemas": [GROUP],
            "id": str(group.id),
            "displayName": team.name,
            "members": [{"value": str(member)} for member in sorted(members.get(group.id, set()))],
        }
        external_id = group.external_id
    if external_id is not None:
        result["externalId"] = external_id
    return result
