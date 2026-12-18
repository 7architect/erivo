from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import not_found
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.teams.repository import TeamsRepository


class ProjectAccess:
    def __init__(self, session: AsyncSession) -> None:
        self._organizations = OrganizationAccess(session)
        self._teams = TeamsRepository(session)
        self._projects = ProjectRepository(session)

    async def require(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        *,
        write: bool = False,
    ) -> Project:
        organization = await self._organizations.require(
            user,
            organization_ref,
            write=write,
        )
        project = await self._projects.find_by_ref(
            organization.organization.id,
            project_ref,
        )
        if project is None:
            raise not_found()
        if not user.is_superuser and not await self._teams.has_project_access(user.id, project.id):
            raise not_found()
        return project
