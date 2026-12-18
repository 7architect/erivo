from typing import cast

from sqlalchemy import Select, delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import insert_for
from erivo.domains.identity.models import User
from erivo.domains.organizations.models import Membership, Team, TeamMember
from erivo.domains.projects.models import Project, ProjectTeam
from erivo.domains.teams.models import PrivateProject


def visible_projects(user_id: int) -> Select[tuple[int]]:
    private = exists().where(PrivateProject.project_id == Project.id).correlate(Project)
    on_team = (
        select(ProjectTeam.project_id)
        .join(Team, Team.id == ProjectTeam.team_id)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(
            ProjectTeam.project_id == Project.id,
            Team.organization_id == Project.organization_id,
            TeamMember.user_id == user_id,
        )
        .correlate(Project)
        .exists()
    )
    statement = (
        select(Project.id)
        .join(Membership, Membership.organization_id == Project.organization_id)
        .where(
            Membership.user_id == user_id,
            or_(~private, Membership.role.in_(("owner", "manager")), on_team),
        )
        .correlate(None)
    )
    # SQLAlchemy 2.1 unpacks the row type; keep the shared 2.0-style signature.
    return cast(Select[tuple[int]], statement)


class TeamsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_project_access(self, user_id: int, project_id: int) -> bool:
        return (
            await self._session.scalar(visible_projects(user_id).where(Project.id == project_id))
            is not None
        )

    async def list_teams(self, organization_id: int) -> list[Team]:
        statement = select(Team).where(Team.organization_id == organization_id).order_by(Team.slug)
        return list((await self._session.scalars(statement)).all())

    async def find_team(self, organization_id: int, slug: str) -> Team | None:
        statement = select(Team).where(Team.organization_id == organization_id, Team.slug == slug)
        return await self._session.scalar(statement)

    async def create_team(self, organization_id: int, slug: str, name: str) -> Team:
        team = Team(organization_id=organization_id, slug=slug, name=name)
        self._session.add(team)
        await self._session.flush()
        return team

    async def update_team(self, team: Team, slug: str | None, name: str | None) -> Team:
        if slug is not None:
            team.slug = slug
        if name is not None:
            team.name = name
        await self._session.flush()
        return team

    async def delete_team(self, team: Team) -> None:
        await self._session.delete(team)

    async def list_members(self, team: Team) -> list[User]:
        statement = (
            select(User)
            .join(TeamMember, TeamMember.user_id == User.id)
            .join(Membership, Membership.user_id == User.id)
            .where(
                TeamMember.team_id == team.id, Membership.organization_id == team.organization_id
            )
            .order_by(User.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def add_member(self, team_id: int, user_id: int) -> bool:
        statement = (
            insert_for(self._session, TeamMember)
            .values(team_id=team_id, user_id=user_id)
            .on_conflict_do_nothing()
            .returning(TeamMember.user_id)
        )
        return await self._session.scalar(statement) is not None

    async def remove_member(self, team_id: int, user_id: int) -> bool:
        statement = (
            delete(TeamMember)
            .where(TeamMember.team_id == team_id, TeamMember.user_id == user_id)
            .returning(TeamMember.user_id)
        )
        return await self._session.scalar(statement) is not None

    async def project_teams(self, project: Project) -> list[Team]:
        statement = (
            select(Team)
            .join(ProjectTeam, ProjectTeam.team_id == Team.id)
            .where(
                Team.organization_id == project.organization_id,
                ProjectTeam.project_id == project.id,
            )
            .order_by(Team.slug)
        )
        return list((await self._session.scalars(statement)).all())

    async def is_private(self, project_id: int) -> bool:
        return await self._session.get(PrivateProject, project_id) is not None

    async def set_private(self, project_id: int, private: bool) -> bool:
        if private:
            result = await self._session.scalar(
                insert_for(self._session, PrivateProject)
                .values(project_id=project_id)
                .on_conflict_do_nothing()
                .returning(PrivateProject.project_id)
            )
        else:
            result = await self._session.scalar(
                delete(PrivateProject)
                .where(PrivateProject.project_id == project_id)
                .returning(PrivateProject.project_id)
            )
        return result is not None

    async def attach_team(self, project_id: int, team_id: int) -> bool:
        statement = (
            insert_for(self._session, ProjectTeam)
            .values(project_id=project_id, team_id=team_id)
            .on_conflict_do_nothing()
            .returning(ProjectTeam.team_id)
        )
        return await self._session.scalar(statement) is not None

    async def detach_team(self, project_id: int, team_id: int) -> bool:
        statement = (
            delete(ProjectTeam)
            .where(ProjectTeam.project_id == project_id, ProjectTeam.team_id == team_id)
            .returning(ProjectTeam.team_id)
        )
        return await self._session.scalar(statement) is not None
