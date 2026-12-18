from urllib.parse import parse_qsl

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Request, Response
from starlette.responses import RedirectResponse

from erivo.api.errors import DomainError, forbidden
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.schemas import IssuedTokenOut
from erivo.domains.sso.protocol import invalid
from erivo.domains.sso.schemas import (
    BindingId,
    BindingIn,
    BindingOut,
    ExchangeIn,
    Options,
    Protocol,
    StartOut,
)
from erivo.domains.sso.service import FLOW_TTL, HANDOFF_TTL, SsoService

router = APIRouter(route_class=DishkaRoute, tags=["sso"])
_COOKIE = "__Host-erivo-sso"
_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _same_origin(request: Request, service: SsoService) -> None:
    if request.headers.getlist("origin") != [service.origin]:
        raise forbidden()


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _redirect(service: SsoService, fragment: str) -> RedirectResponse:
    return RedirectResponse(
        service.origin + "/login#" + fragment, status_code=303, headers=_NO_STORE
    )


@router.get("/auth/sso/options/")
async def options(service: FromDishka[SsoService]) -> Options:
    return service.options()


@router.post("/auth/sso/{protocol}/start/")
async def start(
    protocol: Protocol, request: Request, response: Response, service: FromDishka[SsoService]
) -> StartOut:
    _same_origin(request, service)
    url, browser = await service.start(protocol, _ip(request))
    response.headers.update(_NO_STORE)
    response.set_cookie(
        _COOKIE,
        browser,
        max_age=FLOW_TTL + HANDOFF_TTL,
        secure=True,
        httponly=True,
        samesite="none" if protocol == "saml" else "lax",
    )
    return StartOut(url=url)


@router.get("/auth/sso/oidc/callback/", response_class=RedirectResponse, status_code=303)
async def oidc_callback(request: Request, service: FromDishka[SsoService]) -> RedirectResponse:
    query = request.query_params
    states, codes, issuers = query.getlist("state"), query.getlist("code"), query.getlist("iss")
    if (
        "error" in query
        or len(states) != 1
        or len(codes) != 1
        or not 0 < len(codes[0]) <= 4096
        or not codes[0].isascii()
        or not codes[0].isprintable()
        or len(issuers) > 1
    ):
        return _redirect(service, "sso_error=1")
    try:
        handoff = await service.callback(
            "oidc",
            request.cookies.get(_COOKIE),
            states[0],
            codes[0],
            response_issuer=issuers[0] if issuers else None,
        )
    except DomainError:
        return _redirect(service, "sso_error=1")
    return _redirect(service, "sso_code=" + handoff)


async def _saml_form(request: Request) -> tuple[str, str]:
    kind = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if kind != "application/x-www-form-urlencoded":
        raise invalid()
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 256 * 1024:
            raise invalid()
        body.extend(chunk)
    try:
        fields = parse_qsl(
            body.decode("ascii"), strict_parsing=True, errors="strict", max_num_fields=2
        )
    except ValueError:
        raise invalid() from None
    if sorted(key for key, _ in fields) != ["RelayState", "SAMLResponse"]:
        raise invalid()
    data = dict(fields)
    return data["RelayState"], data["SAMLResponse"]


@router.post("/auth/sso/saml/callback/", response_class=RedirectResponse, status_code=303)
async def saml_callback(request: Request, service: FromDishka[SsoService]) -> RedirectResponse:
    try:
        state, response = await _saml_form(request)
        handoff = await service.callback("saml", request.cookies.get(_COOKIE), state, response)
    except DomainError:
        return _redirect(service, "sso_error=1")
    return _redirect(service, "sso_code=" + handoff)


@router.post("/auth/sso/exchange/")
async def exchange(
    body: ExchangeIn, request: Request, response: Response, service: FromDishka[SsoService]
) -> IssuedTokenOut:
    _same_origin(request, service)
    token = await service.exchange(request.cookies.get(_COOKIE), body.code, body.otp, _ip(request))
    response.headers.update(_NO_STORE)
    response.delete_cookie(_COOKIE, secure=True, httponly=True, samesite="none")
    return IssuedTokenOut.model_validate(token, from_attributes=True)


@router.get("/organizations/{org}/sso/bindings/")
async def org_bindings(
    org: str, user: FromDishka[AuthenticatedUser], service: FromDishka[SsoService]
) -> list[BindingOut]:
    return [
        BindingOut.model_validate(row, from_attributes=True)
        for row in await service.list_bindings(user, org)
    ]


@router.post("/organizations/{org}/sso/bindings/", status_code=201)
async def propose_binding(
    org: str, body: BindingIn, user: FromDishka[AuthenticatedUser], service: FromDishka[SsoService]
) -> BindingOut:
    return BindingOut.model_validate(await service.propose(user, org, body), from_attributes=True)


@router.delete("/organizations/{org}/sso/bindings/{binding_id}/", status_code=204)
async def remove_org_binding(
    org: str,
    binding_id: BindingId,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[SsoService],
) -> None:
    await service.delete(user, binding_id, org)


@router.get("/auth/sso/bindings/")
async def own_bindings(
    user: FromDishka[AuthenticatedUser], service: FromDishka[SsoService]
) -> list[BindingOut]:
    return [
        BindingOut.model_validate(row, from_attributes=True)
        for row in await service.list_bindings(user)
    ]


@router.post("/auth/sso/bindings/{binding_id}/approve/")
async def approve_binding(
    binding_id: BindingId, user: FromDishka[AuthenticatedUser], service: FromDishka[SsoService]
) -> BindingOut:
    return BindingOut.model_validate(await service.approve(user, binding_id), from_attributes=True)


@router.delete("/auth/sso/bindings/{binding_id}/", status_code=204)
async def remove_own_binding(
    binding_id: BindingId, user: FromDishka[AuthenticatedUser], service: FromDishka[SsoService]
) -> None:
    await service.delete(user, binding_id)
