from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import forbidden, not_found
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.models import Organization
from erivo.domains.organizations.repository import OrganizationRepository


@dataclass(frozen=True, slots=True)
class OrganizationAccessInfo:
    organization: Organization
    role: str


class OrganizationAccess:
    def __init__(self, session: AsyncSession) -> None:
        self._repository = OrganizationRepository(session)

    async def require(
        self,
        user: AuthenticatedUser,
        reference: str,
        *,
        write: bool = False,
        owner: bool = False,
    ) -> OrganizationAccessInfo:
        organization = await self._repository.find_by_ref(reference)
        if organization is None:
            raise not_found()
        if user.is_superuser:
            return OrganizationAccessInfo(organization, "owner")

        membership = await self._repository.find_membership(organization.id, user.id)
        if membership is None:
            raise forbidden()
        if owner and membership.role != "owner":
            raise forbidden()
        if write and membership.role not in ("owner", "manager"):
            raise forbidden()
        return OrganizationAccessInfo(organization, membership.role)
