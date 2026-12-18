from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.identity.models import User
from erivo.domains.organizations.models import Membership
from erivo.domains.sso.models import SsoBinding


class SsoRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def active_user(self, user_id: int) -> User | None:
        return await self._session.scalar(
            select(User).where(User.id == user_id, User.is_active.is_(True))
        )

    async def member(self, organization_id: int, user_id: int) -> User | None:
        return await self._session.scalar(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.organization_id == organization_id,
                User.id == user_id,
                User.is_active.is_(True),
            )
        )

    async def add(self, binding: SsoBinding) -> None:
        self._session.add(binding)
        await self._session.flush()

    async def list(
        self, *, organization_id: int | None = None, user_id: int | None = None
    ) -> list[SsoBinding]:
        query = select(SsoBinding)
        if organization_id is not None:
            query = query.where(SsoBinding.organization_id == organization_id)
        if user_id is not None:
            query = query.where(SsoBinding.user_id == user_id)
        return list((await self._session.scalars(query.order_by(SsoBinding.id))).all())

    async def approve(self, binding_id: str, user_id: int) -> SsoBinding | None:
        return await self._session.scalar(
            update(SsoBinding)
            .where(SsoBinding.id == binding_id, SsoBinding.user_id == user_id)
            .values(approved=True)
            .returning(SsoBinding)
        )

    async def delete(
        self, binding_id: str, *, organization_id: int | None = None, user_id: int | None = None
    ) -> SsoBinding | None:
        query = delete(SsoBinding).where(SsoBinding.id == binding_id)
        if organization_id is not None:
            query = query.where(SsoBinding.organization_id == organization_id)
        if user_id is not None:
            query = query.where(SsoBinding.user_id == user_id)
        return await self._session.scalar(query.returning(SsoBinding))

    async def lookup(self, protocol: str, issuer: str, subject: str) -> SsoBinding | None:
        return await self._session.scalar(
            select(SsoBinding).where(
                SsoBinding.protocol == protocol,
                SsoBinding.issuer == issuer,
                SsoBinding.subject == subject,
                SsoBinding.approved.is_(True),
            )
        )

    async def lock_approved(self, binding_id: str, user_id: int) -> SsoBinding | None:
        return await self._session.scalar(
            select(SsoBinding)
            .where(
                SsoBinding.id == binding_id,
                SsoBinding.user_id == user_id,
                SsoBinding.approved.is_(True),
            )
            .with_for_update()
        )
