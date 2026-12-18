from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import not_found
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.repository import IssueRepository, IssueWithProject
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.teams.repository import TeamsRepository


class IssueAccess:
    def __init__(self, session: AsyncSession) -> None:
        self._issues = IssueRepository(session)
        self._organizations = OrganizationAccess(session)
        self._teams = TeamsRepository(session)

    async def require(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None = None,
        *,
        write: bool = False,
    ) -> IssueWithProject:
        issue = await self._issues.find(issue_id)
        if issue is None:
            raise not_found()

        reference = organization_ref or str(issue.organization_id)
        organization = await self._organizations.require(user, reference, write=write)
        if organization.organization.id != issue.organization_id:
            raise not_found()
        if not user.is_superuser and not await self._teams.has_project_access(
            user.id, issue.issue.project_id
        ):
            raise not_found()
        return issue
