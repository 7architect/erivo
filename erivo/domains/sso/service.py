import asyncio
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from redis.asyncio import Redis

from erivo.api.errors import DomainError, forbidden, not_found
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser, IssuedToken
from erivo.domains.identity.factors import invalid_code, verified_counter
from erivo.domains.identity.repository import IdentityRepository
from erivo.domains.identity.service import digest
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.sso.models import SsoBinding
from erivo.domains.sso.protocol import https_url, invalid, subject_valid
from erivo.domains.sso.repository import SsoRepository
from erivo.domains.sso.schemas import BindingIn, BrowserFlow, Handoff, Options, Protocol

logger = logging.getLogger(__name__)
FLOW_TTL = 600
HANDOFF_TTL = 180
_OPAQUE_CODE = re.compile(r"[A-Za-z0-9_-]{43}")
_RATE_SCRIPT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], 60) end
return n
"""


class SsoService:
    def __init__(
        self,
        database: Database,
        redis: Redis,
        settings: Settings,
        client: httpx.AsyncClient,
        box: SecretBox,
    ) -> None:
        self._database = database
        self._redis = redis
        self._settings = settings
        self._client = client
        self._box = box
        self.origin = settings.PUBLIC_URL.rstrip("/")

    def _issuer(self, protocol: Protocol) -> str:
        if not https_url(self.origin) or urlsplit(self.origin).path or "?" in self.origin:
            return ""
        if protocol == "oidc":
            issuer = self._settings.OIDC_ISSUER
            if (
                not self._settings.OIDC_CLIENT_ID
                or not self._settings.OIDC_CLIENT_SECRET
                or not https_url(issuer)
                or "?" in issuer
            ):
                return ""
        else:
            issuer = self._settings.SAML_ENTITY_ID
            if not self._settings.SAML_IDP_CERT or not https_url(self._settings.SAML_SSO_URL):
                return ""
        if not issuer or not issuer.isprintable() or len(issuer.encode()) > 512:
            return ""
        return issuer

    def options(self) -> Options:
        return Options(oidc=bool(self._issuer("oidc")), saml=bool(self._issuer("saml")))

    def _callback_uri(self, protocol: Protocol) -> str:
        return f"{self.origin}/api/0/auth/sso/{protocol}/callback/"

    async def _rate(self, key: str, limit: int) -> None:
        attempts = await self._redis.eval(_RATE_SCRIPT, 1, f"sso:limit:{digest(key)}")
        if int(attempts) > limit:
            raise DomainError(429, "rate_limited", "Too many login attempts")

    @staticmethod
    def _key(kind: str, browser: str | None, value: str) -> str:
        if not browser or not _OPAQUE_CODE.fullmatch(browser) or not _OPAQUE_CODE.fullmatch(value):
            raise invalid()
        return f"sso:{kind}:{digest(browser + value)}"

    async def start(self, protocol: Protocol, ip: str) -> tuple[str, str]:
        issuer = self._issuer(protocol)
        if not issuer:
            raise not_found()
        await self._rate(f"start:{ip}", 30)
        browser, state = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        flow = BrowserFlow(protocol=protocol, issuer=issuer, challenge=secrets.token_urlsafe(32))
        redirect_uri = self._callback_uri(protocol)
        if protocol == "oidc":
            from erivo.domains.sso import oidc

            flow.verifier = secrets.token_urlsafe(32)
            url = await oidc.authorization_url(
                self._client, flow, self._settings.OIDC_CLIENT_ID, redirect_uri, state
            )
        else:
            from erivo.domains.sso import saml

            url, flow.challenge = await asyncio.to_thread(
                saml.authorization_url,
                self._settings.SAML_SSO_URL,
                flow.issuer,
                redirect_uri,
                state,
                self._settings.SAML_IDP_CERT,
            )
        await self._redis.set(
            self._key(f"state:{protocol}", browser, state), flow.model_dump_json(), ex=FLOW_TTL
        )
        return url, browser

    async def callback(
        self,
        protocol: Protocol,
        browser: str | None,
        state: str,
        response: str,
        *,
        response_issuer: str | None = None,
    ) -> str:
        # A wrong browser cannot consume the legitimate browser's state.
        key = self._key(f"state:{protocol}", browser, state)
        stored = await self._redis.getdel(key)
        if stored is None:
            raise invalid()
        flow = BrowserFlow.model_validate_json(stored)
        if (
            flow.protocol != protocol
            or flow.issuer != self._issuer(protocol)
            or not response
            or (response_issuer is not None and response_issuer != flow.issuer)
        ):
            raise invalid()
        redirect_uri = self._callback_uri(protocol)
        if protocol == "oidc":
            from erivo.domains.sso import oidc

            subject = await oidc.exchange_code(
                self._client,
                flow,
                self._settings.OIDC_CLIENT_ID,
                self._settings.OIDC_CLIENT_SECRET,
                redirect_uri,
                response,
            )
        else:
            from erivo.domains.sso import saml

            subject = await asyncio.to_thread(
                saml.verify_response, response, flow, redirect_uri, self._settings.SAML_IDP_CERT
            )
        async with self._database.session() as session:
            repo = SsoRepository(session)
            binding = await repo.lookup(protocol, flow.issuer, subject)
            account = await repo.active_user(binding.user_id) if binding else None
            if binding is None or account is None:
                raise invalid()
            handoff = Handoff(
                binding_id=binding.id,
                user_id=account.id,
                password_digest=digest(account.password_hash),
            )
        code = secrets.token_urlsafe(32)
        await self._redis.set(
            self._key("code", browser, code), handoff.model_dump_json(), ex=HANDOFF_TTL
        )
        return code

    async def exchange(
        self, browser: str | None, code: str, otp: str | None, ip: str
    ) -> IssuedToken:
        key = self._key("code", browser, code)
        await self._rate(f"exchange:{ip}", 30)
        stored = await self._redis.get(key)
        if stored is None:
            raise invalid()
        handoff = Handoff.model_validate_json(stored)
        if otp is not None:
            await self._rate(f"otp:{handoff.user_id}", 10)
        token = secrets.token_urlsafe(32)
        expires = datetime.now(UTC) + timedelta(seconds=self._settings.SESSION_TTL_SECONDS)
        async with self._database.transaction() as session:
            repo = SsoRepository(session)
            identity = IdentityRepository(session)
            account = await repo.active_user(handoff.user_id)
            if (
                account is None
                or digest(account.password_hash) != handoff.password_digest
                or not await identity.lock_user(handoff.user_id, account.password_hash)
            ):
                raise invalid()
            binding = await repo.lock_approved(handoff.binding_id, account.id)
            if binding is None or binding.issuer != self._issuer(binding.protocol):
                raise invalid()
            factor = await identity.authenticator(account.id)
            if factor:
                counter = verified_counter(self._box.decrypt(factor.encrypted_secret), otp)
                if not await identity.use_counter(account.id, counter):
                    raise invalid_code()
            # Missing/incorrect MFA rolls back without consuming the handoff. Successful
            # redemption must atomically consume it before issuing the ordinary session.
            if await self._redis.getdel(key) != stored:
                raise invalid()
            row = await identity.create_token(account.id, "session", digest(token), ["*"], expires)
        logger.info("SSO login: user=%s binding=%s", handoff.user_id, handoff.binding_id)
        return IssuedToken(row.id, row.name, row.scopes, token)

    async def list_bindings(
        self, actor: AuthenticatedUser, org: str | None = None
    ) -> list[SsoBinding]:
        actor.require_scope("*")
        async with self._database.session() as session:
            repo = SsoRepository(session)
            if org is None:
                return await repo.list(user_id=actor.id)
            access = await OrganizationAccess(session).require(actor, org, write=True)
            return await repo.list(organization_id=access.organization.id)

    async def propose(self, actor: AuthenticatedUser, org: str, body: BindingIn) -> SsoBinding:
        actor.require_scope("*")
        issuer = self._issuer(body.protocol)
        if not issuer:
            raise not_found()
        if not subject_valid(body.subject) or (
            body.protocol == "oidc" and not body.subject.isascii()
        ):
            raise DomainError(400, "sso_subject", "Invalid SSO subject")
        async with self._database.transaction() as session:
            access = await OrganizationAccess(session).require(actor, org, write=True)
            repo = SsoRepository(session)
            target = await repo.member(access.organization.id, body.user_id)
            if target is None:
                raise not_found()
            if target.is_superuser and not actor.is_superuser:
                raise forbidden()
            binding = SsoBinding(
                id=uuid4().hex,
                organization_id=access.organization.id,
                user_id=target.id,
                protocol=body.protocol,
                issuer=issuer,
                subject=body.subject,
            )
            await repo.add(binding)
        logger.info("SSO binding proposed: actor=%s binding=%s", actor.id, binding.id)
        return binding

    async def approve(self, actor: AuthenticatedUser, binding_id: str) -> SsoBinding:
        actor.require_scope("*")
        async with self._database.transaction() as session:
            binding = await SsoRepository(session).approve(binding_id, actor.id)
            if binding is None or binding.issuer != self._issuer(binding.protocol):
                raise not_found()
        logger.info("SSO binding approved: actor=%s binding=%s", actor.id, binding_id)
        return binding

    async def delete(
        self, actor: AuthenticatedUser, binding_id: str, org: str | None = None
    ) -> None:
        actor.require_scope("*")
        async with self._database.transaction() as session:
            repo = SsoRepository(session)
            if org is None:
                binding = await repo.delete(binding_id, user_id=actor.id)
            else:
                access = await OrganizationAccess(session).require(actor, org, write=True)
                binding = await repo.delete(binding_id, organization_id=access.organization.id)
            if binding is None:
                raise not_found()
        logger.info("SSO binding removed: actor=%s binding=%s", actor.id, binding_id)
