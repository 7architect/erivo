from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.identity.models import User
from erivo.domains.organizations.models import Membership, Team, TeamMember
from erivo.domains.scim.models import ScimGroup, ScimGroupMember, ScimUser
from erivo.domains.scim.protocol import EqualityFilter, Resource, ScimError

type Row = ScimUser | tuple[ScimGroup, Team]


class ScimRepository:
    def __init__(self, session: AsyncSession, organization_id: int) -> None:
        self.session = session
        self.organization_id = organization_id

    def _users(self) -> Select[ScimUser]:
        return select(ScimUser).where(ScimUser.organization_id == self.organization_id)

    def _groups(self) -> Select[ScimGroup, Team]:
        return (
            select(ScimGroup, Team)
            .join(Team, Team.id == ScimGroup.team_id)
            .where(
                ScimGroup.organization_id == self.organization_id,
                Team.organization_id == self.organization_id,
            )
        )

    async def user(self, resource_id: UUID) -> ScimUser:
        row = await self.session.scalar(self._users().where(ScimUser.id == resource_id))
        if row is None:
            raise ScimError(404, "User not found")
        return row

    async def group(self, resource_id: UUID) -> tuple[ScimGroup, Team]:
        row = (
            await self.session.execute(self._groups().where(ScimGroup.id == resource_id))
        ).one_or_none()
        if row is None:
            raise ScimError(404, "Group not found")
        group, team = row
        return group, team

    async def page(
        self,
        resource: Resource,
        equality: EqualityFilter | None,
        start: int,
        count: int,
    ) -> tuple[int, Sequence[Row]]:
        if resource == "Users":
            users = self._users()
            if equality:
                column = {
                    "id": ScimUser.id,
                    "username": ScimUser.username_key,
                    "externalid": ScimUser.external_id,
                    "active": ScimUser.active,
                }[equality.attribute]
                users = users.where(column == equality.value)
            total = await self.session.scalar(select(func.count()).select_from(users.subquery()))
            if not count:
                return total or 0, []
            rows = await self.session.scalars(
                users.order_by(ScimUser.id).offset(start - 1).limit(count)
            )
            return total or 0, rows.all()

        groups = self._groups()
        if equality and equality.attribute == "members.value":
            groups = groups.join(ScimGroupMember, ScimGroupMember.group_id == ScimGroup.id).where(
                ScimGroupMember.scim_user_id == equality.value
            )
        elif equality:
            column = {
                "id": ScimGroup.id,
                "displayname": func.lower(Team.name),
                "externalid": ScimGroup.external_id,
            }[equality.attribute]
            value = equality.value
            groups = groups.where(
                column == (func.lower(value) if equality.attribute == "displayname" else value)
            )
        total = await self.session.scalar(select(func.count()).select_from(groups.subquery()))
        if not count:
            return total or 0, []
        result = await self.session.execute(
            groups.order_by(ScimGroup.id).offset(start - 1).limit(count)
        )
        return total or 0, [(group, team) for group, team in result]

    async def member_ids(self, group_ids: Sequence[UUID]) -> dict[UUID, set[UUID]]:
        members: dict[UUID, set[UUID]] = {}
        if group_ids:
            statement = select(ScimGroupMember.group_id, ScimGroupMember.scim_user_id).where(
                ScimGroupMember.group_id.in_(group_ids)
            )
            for group_id, user_id in await self.session.execute(statement):
                members.setdefault(group_id, set()).add(user_id)
        return members

    async def assignment_users(self, user_ids: set[UUID]) -> dict[UUID, ScimUser]:
        if not user_ids:
            return {}
        result = await self.session.scalars(self._users().where(ScimUser.id.in_(user_ids)))
        return {row.id: row for row in result}

    async def assigned_teams(self, scim_user_id: UUID) -> list[int]:
        statement = (
            select(ScimGroup.team_id)
            .join(ScimGroupMember, ScimGroupMember.group_id == ScimGroup.id)
            .where(
                ScimGroup.organization_id == self.organization_id,
                ScimGroupMember.scim_user_id == scim_user_id,
            )
        )
        return list(await self.session.scalars(statement))

    async def remove_assignments(self, scim_user_id: UUID) -> None:
        await self.session.execute(
            delete(ScimGroupMember).where(ScimGroupMember.scim_user_id == scim_user_id)
        )

    async def remove_from_group(self, group_id: UUID, user_ids: set[UUID]) -> None:
        await self.session.execute(
            delete(ScimGroupMember).where(
                ScimGroupMember.group_id == group_id, ScimGroupMember.scim_user_id.in_(user_ids)
            )
        )

    async def account(self, user_id: int) -> User | None:
        return await self.session.scalar(select(User).where(User.id == user_id).with_for_update())

    async def membership(self, user_id: int, *, lock: bool = True) -> Membership | None:
        statement = select(Membership).where(
            Membership.organization_id == self.organization_id,
            Membership.user_id == user_id,
        )
        return await self.session.scalar(statement.with_for_update() if lock else statement)

    async def suspend_member(self, membership: Membership) -> None:
        await self.session.delete(membership)
        teams = select(Team.id).where(Team.organization_id == self.organization_id)
        await self.session.execute(
            delete(TeamMember).where(
                TeamMember.user_id == membership.user_id, TeamMember.team_id.in_(teams)
            )
        )
