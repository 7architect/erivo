from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import not_found
from erivo.core.db import Database
from erivo.domains.audit.models import AuditEvent, AuditField
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.organizations.models import Team
from erivo.domains.organizations.repository import OrganizationRepository
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.teams.repository import TeamsRepository


@dataclass(frozen=True, slots=True)
class ProjectTeams:
    is_private: bool
    teams: list[Team]


async def _require_team(repository: TeamsRepository, organization_id: int, slug: str) -> Team:
    team = await repository.find_team(organization_id, slug)
    if team is None:
        raise not_found()
    return team


async def _read_project_teams(repository: TeamsRepository, project: Project) -> ProjectTeams:
    return ProjectTeams(
        await repository.is_private(project.id), await repository.project_teams(project)
    )


async def _lock_organization(session: AsyncSession, user: AuthenticatedUser, org: str) -> int:
    await OrganizationRepository(session).lock_by_ref(org)
    return (await OrganizationAccess(session).require(user, org, write=True)).organization.id


async def _lock_project(
    session: AsyncSession, user: AuthenticatedUser, org: str, project: str
) -> Project:
    await OrganizationRepository(session).lock_by_ref(org)
    target = await ProjectAccess(session).require(user, org, project, write=True)
    locked = (await ProjectRepository(session).lock_many([target.id])).get(target.id)
    if locked is None:
        raise not_found()
    return locked


class TeamsService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_teams(self, user: AuthenticatedUser, org: str) -> list[Team]:
        async with self._database.session() as session:
            access = await OrganizationAccess(session).require(user, org)
            return await TeamsRepository(session).list_teams(access.organization.id)

    async def get_team(self, user: AuthenticatedUser, org: str, slug: str) -> Team:
        async with self._database.session() as session:
            access = await OrganizationAccess(session).require(user, org)
            return await _require_team(TeamsRepository(session), access.organization.id, slug)

    async def create_team(self, user: AuthenticatedUser, org: str, slug: str, name: str) -> Team:
        async with self._database.transaction() as session:
            organization_id = await _lock_organization(session, user, org)
            team = await TeamsRepository(session).create_team(organization_id, slug, name)
            AuditRepository(session).record(user, organization_id, AuditEvent.TEAM_CREATED, team.id)
            return team

    async def update_team(
        self,
        user: AuthenticatedUser,
        org: str,
        slug: str,
        *,
        new_slug: str | None,
        name: str | None,
    ) -> Team:
        async with self._database.transaction() as session:
            organization_id = await _lock_organization(session, user, org)
            repository = TeamsRepository(session)
            team = await _require_team(repository, organization_id, slug)
            fields = tuple(
                field
                for field, changed in (
                    (AuditField.SLUG, new_slug is not None and new_slug != team.slug),
                    (AuditField.NAME, name is not None and name != team.name),
                )
                if changed
            )
            team = await repository.update_team(team, new_slug, name)
            if fields:
                AuditRepository(session).record(
                    user, organization_id, AuditEvent.TEAM_UPDATED, team.id, fields=fields
                )
            return team

    async def delete_team(self, user: AuthenticatedUser, org: str, slug: str) -> None:
        async with self._database.transaction() as session:
            organization_id = await _lock_organization(session, user, org)
            repository = TeamsRepository(session)
            team = await _require_team(repository, organization_id, slug)
            await repository.delete_team(team)
            AuditRepository(session).record(user, organization_id, AuditEvent.TEAM_DELETED, team.id)

    async def list_members(self, user: AuthenticatedUser, org: str, slug: str) -> list[User]:
        async with self._database.session() as session:
            access = await OrganizationAccess(session).require(user, org)
            repository = TeamsRepository(session)
            team = await _require_team(repository, access.organization.id, slug)
            return await repository.list_members(team)

    async def add_member(self, user: AuthenticatedUser, org: str, slug: str, user_id: int) -> None:
        async with self._database.transaction() as session:
            organization_id = await _lock_organization(session, user, org)
            repository = TeamsRepository(session)
            team = await _require_team(repository, organization_id, slug)
            if (
                await OrganizationRepository(session).find_membership(organization_id, user_id)
                is None
            ):
                raise not_found()
            if await repository.add_member(team.id, user_id):
                AuditRepository(session).record(
                    user, organization_id, AuditEvent.TEAM_MEMBER_ADDED, team.id, member_id=user_id
                )

    async def remove_member(
        self, user: AuthenticatedUser, org: str, slug: str, user_id: int
    ) -> None:
        async with self._database.transaction() as session:
            organization_id = await _lock_organization(session, user, org)
            repository = TeamsRepository(session)
            team = await _require_team(repository, organization_id, slug)
            if await repository.remove_member(team.id, user_id):
                AuditRepository(session).record(
                    user,
                    organization_id,
                    AuditEvent.TEAM_MEMBER_REMOVED,
                    team.id,
                    member_id=user_id,
                )

    async def project_teams(self, user: AuthenticatedUser, org: str, project: str) -> ProjectTeams:
        async with self._database.session() as session:
            target = await ProjectAccess(session).require(user, org, project)
            return await _read_project_teams(TeamsRepository(session), target)

    async def attach_team(self, user: AuthenticatedUser, org: str, project: str, slug: str) -> None:
        async with self._database.transaction() as session:
            target = await _lock_project(session, user, org, project)
            repository = TeamsRepository(session)
            team = await _require_team(repository, target.organization_id, slug)
            audit = AuditRepository(session)
            if await repository.set_private(target.id, True):
                audit.record(
                    user,
                    target.organization_id,
                    AuditEvent.PROJECT_PRIVACY_UPDATED,
                    target.id,
                    project_id=target.id,
                    is_private=True,
                )
            if await repository.attach_team(target.id, team.id):
                audit.record(
                    user,
                    target.organization_id,
                    AuditEvent.PROJECT_TEAM_ADDED,
                    team.id,
                    project_id=target.id,
                )

    async def detach_team(self, user: AuthenticatedUser, org: str, project: str, slug: str) -> None:
        async with self._database.transaction() as session:
            target = await _lock_project(session, user, org, project)
            repository = TeamsRepository(session)
            team = await _require_team(repository, target.organization_id, slug)
            if await repository.detach_team(target.id, team.id):
                AuditRepository(session).record(
                    user,
                    target.organization_id,
                    AuditEvent.PROJECT_TEAM_REMOVED,
                    team.id,
                    project_id=target.id,
                )

    async def set_private(
        self,
        user: AuthenticatedUser,
        org: str,
        project: str,
        is_private: bool,
    ) -> ProjectTeams:
        async with self._database.transaction() as session:
            target = await _lock_project(session, user, org, project)
            repository = TeamsRepository(session)
            if await repository.set_private(target.id, is_private):
                AuditRepository(session).record(
                    user,
                    target.organization_id,
                    AuditEvent.PROJECT_PRIVACY_UPDATED,
                    target.id,
                    project_id=target.id,
                    is_private=is_private,
                )
            return await _read_project_teams(repository, target)
