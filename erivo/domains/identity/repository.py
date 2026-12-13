from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, insert, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import ApiToken, Authenticator, User


class IdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_active_user_by_email(self, email: str) -> User | None:
        statement = select(User).where(User.email == email, User.is_active.is_(True))
        return await self._session.scalar(statement)

    async def find_user_by_email(self, email: str) -> User | None:
        statement = select(User).where(User.email == email)
        return await self._session.scalar(statement)

    async def has_users(self) -> bool:
        return bool(await self._session.scalar(select(exists().where(User.id.is_not(None)))))

    async def create_first_admin(self, email: str, password_hash: str) -> bool:
        values = select(literal(email), literal(password_hash), literal(True)).where(
            ~exists(select(User.id))
        )
        statement = (
            insert(User)
            .from_select(["email", "password_hash", "is_superuser"], values)
            .returning(User.id)
        )
        return await self._session.scalar(statement) is not None

    async def create_user(
        self,
        email: str,
        password_hash: str,
        *,
        is_superuser: bool,
    ) -> User:
        user = User(
            email=email,
            password_hash=password_hash,
            is_superuser=is_superuser,
        )
        self._session.add(user)
        await self._session.flush()
        return user

    async def create_token(
        self,
        user_id: int,
        name: str,
        token_hash: str,
        scopes: list[str],
        expires_at: datetime | None,
    ) -> ApiToken:
        token = ApiToken(
            user_id=user_id,
            name=name,
            token_hash=token_hash,
            scopes=scopes,
            expires_at=expires_at,
        )
        self._session.add(token)
        await self._session.flush()
        return token

    async def find_authenticated(self, token_hash: str) -> AuthenticatedUser | None:
        now = datetime.now(UTC)
        statement = (
            select(User, ApiToken)
            .join(ApiToken, ApiToken.user_id == User.id)
            .where(
                ApiToken.token_hash == token_hash,
                User.is_active.is_(True),
                (ApiToken.expires_at.is_(None)) | (ApiToken.expires_at > now),
            )
        )
        row = (await self._session.execute(statement)).first()
        if row is None:
            return None
        user = row[0]
        token = row[1]
        return AuthenticatedUser(
            user_id=user.id,
            email=user.email,
            is_superuser=user.is_superuser,
            token_id=token.id,
            scopes=token.scopes,
        )

    async def touch_token(self, token_id: int) -> None:
        now = datetime.now(UTC)
        stale_before = now - timedelta(minutes=1)
        statement = (
            update(ApiToken)
            .where(
                ApiToken.id == token_id,
                (ApiToken.last_used_at.is_(None)) | (ApiToken.last_used_at < stale_before),
            )
            .values(last_used_at=now)
        )
        await self._session.execute(statement)

    async def delete_token(self, token_id: int, user_id: int | None = None) -> None:
        statement = delete(ApiToken).where(ApiToken.id == token_id)
        if user_id is not None:
            statement = statement.where(ApiToken.user_id == user_id)
        await self._session.execute(statement)

    async def list_tokens(self, user_id: int) -> list[ApiToken]:
        statement = select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.id)
        return list((await self._session.scalars(statement)).all())

    async def lock_user(self, user_id: int, password_hash: str) -> bool:
        statement = (
            update(User)
            .where(
                User.id == user_id, User.password_hash == password_hash, User.is_active.is_(True)
            )
            .values(password_hash=password_hash)
            .returning(User.id)
        )
        return await self._session.scalar(statement) is not None

    async def reset_password(self, user_id: int, new_hash: str) -> None:
        await self._session.execute(
            update(User).where(User.id == user_id).values(password_hash=new_hash)
        )
        await self._session.execute(delete(ApiToken).where(ApiToken.user_id == user_id))

    async def end_sessions(self, user_id: int, keep: int | None = None) -> None:
        rows = await self.list_tokens(user_id)
        ids = [row.id for row in rows if row.scopes == ["*"] and row.id != keep]
        if ids:
            await self._session.execute(delete(ApiToken).where(ApiToken.id.in_(ids)))

    async def authenticator(self, user_id: int) -> Authenticator | None:
        return await self._session.get(Authenticator, user_id)

    async def add_factor(self, user_id: int, encrypted: str, counter: int) -> None:
        self._session.add(
            Authenticator(user_id=user_id, encrypted_secret=encrypted, last_counter=counter)
        )
        await self._session.flush()

    async def delete_factor(self, user_id: int) -> None:
        await self._session.execute(delete(Authenticator).where(Authenticator.user_id == user_id))

    async def use_counter(self, user_id: int, counter: int) -> bool:
        statement = (
            update(Authenticator)
            .where(Authenticator.user_id == user_id, Authenticator.last_counter < counter)
            .values(last_counter=counter)
            .returning(Authenticator.user_id)
        )
        return await self._session.scalar(statement) is not None
