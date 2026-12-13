import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from redis.asyncio import Redis

from erivo.api.errors import DomainError, forbidden, not_found
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser, IssuedToken
from erivo.domains.identity.factors import invalid_code, new_key, verified_counter
from erivo.domains.identity.models import ApiToken, User
from erivo.domains.identity.notification import send_link
from erivo.domains.identity.repository import IdentityRepository
from erivo.domains.organizations.repository import OrganizationRepository


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class IdentityService:
    def __init__(self, database: Database, redis: Redis, settings: Settings) -> None:
        self._database = database
        self._redis = redis
        self._settings = settings
        self._passwords = PasswordHasher()
        self._box = SecretBox(settings.SECRET_KEY)

    async def needs_admin(self) -> bool:
        if not self._settings.standalone or self._settings.ENABLE_USER_REGISTRATION:
            return False
        async with self._database.session() as session:
            return not await IdentityRepository(session).has_users()

    async def bootstrap(self, email: str, password: str) -> None:
        if not await self.needs_admin():
            raise forbidden()
        password_hash = await asyncio.to_thread(self._passwords.hash, password)
        async with self._database.transaction() as session:
            if not await IdentityRepository(session).create_first_admin(
                email.strip().lower(), password_hash
            ):
                raise forbidden()

    async def create_user(
        self,
        email: str,
        password: str,
        *,
        is_superuser: bool = False,
        invitation: str | None = None,
    ) -> User:
        password_hash = await asyncio.to_thread(self._passwords.hash, password)
        async with self._database.transaction() as session:
            normalized = email.strip().lower()
            organizations = OrganizationRepository(session)
            invited = None
            if invitation is not None:
                invited = await organizations.accept_invitation(digest(invitation), normalized)
                if invited is None:
                    raise not_found()
            user = await IdentityRepository(session).create_user(
                normalized,
                password_hash,
                is_superuser=is_superuser,
            )
            if invited:
                await organizations.add_member(invited.organization_id, user.id, invited.role)
            return user

    async def issue_token(
        self,
        user_id: int,
        name: str,
        scopes: list[str],
        expires_at: datetime | None = None,
    ) -> IssuedToken:
        token = secrets.token_urlsafe(32)
        async with self._database.transaction() as session:
            row = await IdentityRepository(session).create_token(
                user_id=user_id,
                name=name,
                token_hash=digest(token),
                scopes=scopes,
                expires_at=expires_at,
            )
        return IssuedToken(id=row.id, name=row.name, scopes=row.scopes, token=token)

    async def login(
        self, email: str, password: str, ip: str, code: str | None = None
    ) -> IssuedToken:
        await self._check_login_rate(ip)
        async with self._database.session() as session:
            user = await IdentityRepository(session).find_active_user_by_email(
                email.strip().lower()
            )
        if user is None or not await self._verify_password(user, password):
            raise DomainError(401, "invalid_credentials", "Invalid credentials")

        expires_at = datetime.now(UTC) + timedelta(seconds=self._settings.SESSION_TTL_SECONDS)
        token = secrets.token_urlsafe(32)
        async with self._database.transaction() as session:
            repo = IdentityRepository(session)
            if not await repo.lock_user(user.id, user.password_hash):
                raise forbidden()
            factor = await repo.authenticator(user.id)
            if factor:
                counter = verified_counter(self._box.decrypt(factor.encrypted_secret), code)
                if not await repo.use_counter(user.id, counter):
                    raise invalid_code()
            row = await repo.create_token(user.id, "session", digest(token), ["*"], expires_at)
        return IssuedToken(id=row.id, name=row.name, scopes=row.scopes, token=token)

    async def authenticate(self, token: str) -> AuthenticatedUser:
        async with self._database.transaction() as session:
            repository = IdentityRepository(session)
            user = await repository.find_authenticated(digest(token))
            if user is None:
                raise DomainError(401, "unauthorized", "Invalid token")
            await repository.touch_token(user.token_id)
            return user

    async def logout(self, user: AuthenticatedUser) -> None:
        async with self._database.transaction() as session:
            await IdentityRepository(session).delete_token(user.token_id)

    async def list_tokens(self, user: AuthenticatedUser) -> list[ApiToken]:
        async with self._database.session() as session:
            return await IdentityRepository(session).list_tokens(user.id)

    async def revoke_token(self, user: AuthenticatedUser, token_id: int) -> None:
        async with self._database.transaction() as session:
            await IdentityRepository(session).delete_token(token_id, user.id)

    async def _verify_password(self, user: User, password: str) -> bool:
        try:
            return await asyncio.to_thread(
                self._passwords.verify,
                user.password_hash,
                password,
            )
        except (VerificationError, InvalidHashError):
            return False

    async def _check_login_rate(self, ip: str) -> None:
        key = f"login:{digest(ip)}"
        script = (
            "local n=redis.call('INCR',KEYS[1]); "
            "if n==1 then redis.call('EXPIRE',KEYS[1],60) end; "
            "return n"
        )
        attempts = int(await self._redis.eval(script, 1, key))
        if attempts > 15:
            raise DomainError(429, "rate_limited", "Too many login attempts")

    async def end_sessions(self, user: AuthenticatedUser) -> None:
        async with self._database.transaction() as session:
            await IdentityRepository(session).end_sessions(user.id)

    async def has_factor(self, user: AuthenticatedUser) -> bool:
        async with self._database.session() as session:
            return await IdentityRepository(session).authenticator(user.id) is not None

    async def _confirm(self, user: AuthenticatedUser, password: str) -> User:
        await self._check_login_rate(f"confirm:{user.id}")
        async with self._database.session() as session:
            row = await IdentityRepository(session).find_active_user_by_email(user.email)
        if not row or row.id != user.id or not await self._verify_password(row, password):
            raise forbidden()
        return row

    async def begin_setup(self, user: AuthenticatedUser, password: str) -> str:
        await self._confirm(user, password)
        if await self.has_factor(user):
            raise forbidden()
        secret = new_key()
        await self._redis.set(f"factor:{user.token_id}", self._box.encrypt(secret), ex=600)
        return secret

    async def enable_factor(self, user: AuthenticatedUser, password: str, code: str) -> None:
        account = await self._confirm(user, password)
        key = f"factor:{user.token_id}"
        encrypted = await self._redis.get(key)
        if not isinstance(encrypted, bytes):
            raise invalid_code()
        counter = verified_counter(self._box.decrypt(encrypted.decode()), code)
        async with self._database.transaction() as session:
            repo = IdentityRepository(session)
            if not await repo.lock_user(user.id, account.password_hash):
                raise forbidden()
            await repo.add_factor(user.id, encrypted.decode(), counter)
            await repo.end_sessions(user.id, keep=user.token_id)
        await self._redis.delete(key)

    async def disable_factor(self, user: AuthenticatedUser, password: str, code: str) -> None:
        account = await self._confirm(user, password)
        async with self._database.transaction() as session:
            repo = IdentityRepository(session)
            if not await repo.lock_user(user.id, account.password_hash):
                raise forbidden()
            factor = await repo.authenticator(user.id)
            if factor is None:
                raise forbidden()
            counter = verified_counter(self._box.decrypt(factor.encrypted_secret), code)
            if counter <= factor.last_counter:
                raise invalid_code()
            await repo.delete_factor(user.id)
            await repo.end_sessions(user.id, keep=user.token_id)

    async def check_recovery_limit(self, ip: str) -> None:
        if not self._settings.EMAIL_URL:
            raise forbidden()
        await self._check_login_rate(f"recovery:{ip}")

    async def send_recovery(self, email: str) -> None:
        normalized = email.strip().lower()
        if not await self._redis.set(f"recovery-limit:{digest(normalized)}", "1", nx=True, ex=60):
            return
        async with self._database.session() as session:
            account = await IdentityRepository(session).find_active_user_by_email(normalized)
        if not account:
            return
        token = secrets.token_urlsafe(32)
        key = f"recovery:{digest(token)}"
        await self._redis.set(key, f"{account.id}:{digest(account.password_hash)}", ex=1800)
        await send_link(
            self._settings,
            account.email,
            "Reset your Erivo password",
            f"reset-password#{token}",
            "30 minutes",
        )

    async def reset_password(self, token: str, password: str) -> None:
        recovery = await self._redis.getdel(f"recovery:{digest(token)}")
        if not isinstance(recovery, bytes):
            raise not_found()
        user_id, expected = recovery.decode().split(":")
        async with self._database.session() as session:
            account = await session.get(User, int(user_id))
        if not account or digest(account.password_hash) != expected:
            raise not_found()
        await self._replace_password(account, password)

    async def admin_reset(self, email: str, password: str, *, clear_factor: bool = False) -> None:
        async with self._database.session() as session:
            account = await IdentityRepository(session).find_active_user_by_email(
                email.strip().lower()
            )
        if not account:
            raise not_found()
        await self._replace_password(account, password, clear_factor=clear_factor)

    async def _replace_password(
        self, account: User, password: str, *, clear_factor: bool = False
    ) -> None:
        password_hash = await asyncio.to_thread(self._passwords.hash, password)
        async with self._database.transaction() as session:
            repo = IdentityRepository(session)
            if not await repo.lock_user(account.id, account.password_hash):
                raise forbidden()
            await repo.reset_password(account.id, password_hash)
            if clear_factor:
                await repo.delete_factor(account.id)
