from datetime import UTC, datetime, timedelta

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, BackgroundTasks, Request

from erivo.api.errors import forbidden
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.schemas import (
    AccountOptions,
    AdminSetup,
    Confirmation,
    FactorConfirmation,
    FactorSetup,
    IssuedTokenOut,
    MeOut,
    PasswordReset,
    RecoveryRequest,
    Registration,
    SecurityStatus,
    SignIn,
    TokenInput,
    TokenOut,
)
from erivo.domains.identity.service import IdentityService

router = APIRouter(route_class=DishkaRoute, tags=["identity"])


@router.post("/auth/login/", response_model=IssuedTokenOut)
async def login(
    body: SignIn,
    request: Request,
    service: FromDishka[IdentityService],
) -> IssuedTokenOut:
    ip = request.client.host if request.client else ""
    token = await service.login(body.email, body.password, ip, body.code)
    return IssuedTokenOut(
        id=token.id,
        name=token.name,
        scopes=token.scopes,
        token=token.token,
    )


@router.post("/auth/register/", status_code=201, response_model=MeOut)
async def register(
    body: Registration,
    settings: FromDishka[Settings],
    service: FromDishka[IdentityService],
) -> MeOut:
    if not settings.ENABLE_USER_REGISTRATION and not body.invitation:
        raise forbidden()
    user = await service.create_user(body.email, body.password, invitation=body.invitation)
    return MeOut(
        id=user.id,
        email=user.email,
        is_superuser=user.is_superuser,
        scopes=["*"],
    )


@router.get("/auth/me/", response_model=MeOut)
async def me(user: FromDishka[AuthenticatedUser]) -> MeOut:
    return MeOut(
        id=user.id,
        email=user.email,
        is_superuser=user.is_superuser,
        scopes=user.scopes,
    )


@router.post("/auth/logout/", status_code=204)
async def logout(
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> None:
    await service.logout(user)


@router.get("/auth/tokens/", response_model=list[TokenOut])
async def list_tokens(
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> list[TokenOut]:
    user.require_scope("*")
    tokens = await service.list_tokens(user)
    return [TokenOut.model_validate(token, from_attributes=True) for token in tokens]


@router.post("/auth/tokens/", status_code=201, response_model=IssuedTokenOut)
async def create_token(
    body: TokenInput,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> IssuedTokenOut:
    user.require_scope("*")
    if "*" in body.scopes or not body.scopes:
        raise forbidden()
    expires = (
        datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None
    )
    token = await service.issue_token(user.id, body.name, body.scopes, expires)
    return IssuedTokenOut(
        id=token.id,
        name=token.name,
        scopes=token.scopes,
        token=token.token,
    )


@router.delete("/auth/tokens/{token_id}/", status_code=204)
async def revoke_token(
    token_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> None:
    user.require_scope("*")
    await service.revoke_token(user, token_id)


@router.get("/auth/options/")
async def account_options(
    settings: FromDishka[Settings], service: FromDishka[IdentityService]
) -> AccountOptions:
    return AccountOptions(
        setup=await service.needs_admin(),
        registration=settings.ENABLE_USER_REGISTRATION,
        recovery=bool(settings.EMAIL_URL),
    )


@router.post("/auth/bootstrap/", status_code=204)
async def bootstrap(
    body: AdminSetup, request: Request, service: FromDishka[IdentityService]
) -> None:
    if request.url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise forbidden()
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
        raise forbidden()
    await service.bootstrap(body.email, body.password)


@router.post("/auth/password/request/", status_code=202)
async def request_password_reset(
    body: RecoveryRequest,
    request: Request,
    tasks: BackgroundTasks,
    service: FromDishka[IdentityService],
) -> dict[str, bool]:
    ip = request.client.host if request.client else ""
    await service.check_recovery_limit(ip)
    tasks.add_task(service.send_recovery, body.email)
    return {"accepted": True}


@router.post("/auth/password/reset/", status_code=204)
async def reset_password(
    body: PasswordReset,
    service: FromDishka[IdentityService],
) -> None:
    await service.reset_password(body.token, body.password)


@router.post("/auth/sessions/end/", status_code=204)
async def end_sessions(
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> None:
    user.require_scope("*")
    await service.end_sessions(user)


@router.get("/auth/security/")
async def security(
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> SecurityStatus:
    user.require_scope("*")
    return SecurityStatus(second_factor=await service.has_factor(user), session_id=user.token_id)


@router.post("/auth/security/setup/")
async def setup(
    body: Confirmation,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> FactorSetup:
    user.require_scope("*")
    return FactorSetup(secret=await service.begin_setup(user, body.password))


@router.post("/auth/security/enable/", status_code=204)
async def enable_factor(
    body: FactorConfirmation,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> None:
    user.require_scope("*")
    await service.enable_factor(user, body.password, body.code)


@router.post("/auth/security/disable/", status_code=204)
async def disable_factor(
    body: FactorConfirmation,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IdentityService],
) -> None:
    user.require_scope("*")
    await service.disable_factor(user, body.password, body.code)
