import json
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any, Self, cast
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from starlette.responses import JSONResponse, Response

from erivo.api.dependencies import bearer
from erivo.api.errors import DomainError
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.scim import discovery
from erivo.domains.scim.protocol import (
    ERROR,
    LIST,
    MAX_PAGE,
    LinkInput,
    Resource,
    ScimError,
    invalid,
    parse_filter,
)
from erivo.domains.scim.service import ScimService

SCIM_MEDIA = "application/scim+json"
MAX_BODY = 256 * 1024


class ScimResponse(JSONResponse):
    media_type = SCIM_MEDIA


def _error(exc: ScimError) -> ScimResponse:
    payload = {"schemas": [ERROR], "status": str(exc.status), "detail": exc.detail}
    if exc.kind:
        payload["scimType"] = exc.kind
    return ScimResponse(
        payload,
        status_code=exc.status,
        headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None,
    )


class ScimRoute(DishkaRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handle(request)
            except ScimError as exc:
                return _error(exc)
            except DomainError as exc:
                return _error(ScimError(exc.status, exc.message))
            except RequestValidationError as exc:
                if any(error["loc"][0] == "path" for error in exc.errors()):
                    return _error(ScimError(404, "Resource not found"))
                return _error(invalid("Invalid SCIM query parameter"))
            except ValidationError as exc:
                field = ".".join(str(part) for part in exc.errors()[0]["loc"])
                return _error(invalid(f"Invalid or missing value: {field or 'resource'}"))
            except IntegrityError:
                return _error(ScimError(409, "SCIM resource conflict", "uniqueness"))

        return route


router = APIRouter(
    prefix="/organizations/{org}/scim",
    tags=["scim"],
    route_class=ScimRoute,
    default_response_class=ScimResponse,
    dependencies=[Depends(bearer)],
)


def _validate_strings(value: object) -> None:
    if isinstance(value, str):
        value.encode("utf-8")
        if "\x00" in value:
            raise ValueError
    elif isinstance(value, list):
        for item in cast(list[object], value):
            _validate_strings(item)
    elif isinstance(value, dict):
        for key, item in cast(dict[str, object], value).items():
            _validate_strings(key)
            _validate_strings(item)


async def _body(request: Request) -> dict[str, object]:
    media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media not in {SCIM_MEDIA, "application/json", "application/json+scim"}:
        raise ScimError(415, "Content-Type must be application/scim+json or application/json")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise ScimError(413, "SCIM request exceeds 256 KiB", "tooMany")
        body.extend(chunk)
    try:
        payload: object = json.loads(body)
        _validate_strings(payload)
    except (ValueError, RecursionError) as exc:
        raise invalid("Invalid JSON body", "invalidSyntax") from exc
    if not isinstance(payload, dict):
        raise invalid("Expected a JSON object", "invalidSyntax")
    return cast(dict[str, object], payload)


def _list(resources: list[dict[str, object]], total: int, start: int = 1) -> dict[str, object]:
    return {
        "schemas": [LIST],
        "totalResults": total,
        "startIndex": start,
        "itemsPerPage": len(resources),
        "Resources": resources,
    }


@dataclass(frozen=True, slots=True)
class Projection:
    attributes: set[str]
    excluded: set[str]

    @classmethod
    def parse(cls, attributes: str | None, excluded: str | None) -> Self:
        if attributes is not None and excluded is not None:
            raise invalid("Use attributes or excludedAttributes, not both")
        return cls(_fields(attributes), _fields(excluded))

    def includes(self, name: str) -> bool:
        key = name.lower()
        return key in {"id", "schemas"} or (
            (not self.attributes or key in self.attributes) and key not in self.excluded
        )


def _fields(value: str | None) -> set[str]:
    return {field.strip().lower() for field in (value or "").split(",") if field.strip()}


def _render(
    row: dict[str, object], resource: Resource, base: str, projection: Projection
) -> dict[str, object]:
    row["meta"] = {"resourceType": resource[:-1], "location": f"{base}/{resource}/{row['id']}"}
    members = row.get("members")
    if isinstance(members, list):
        for member in cast(list[dict[str, str]], members):
            member["$ref"] = f"{base}/Users/{member['value']}"
    return {key: value for key, value in row.items() if projection.includes(key)}


def _base(request: Request, org: str) -> str:
    return str(request.url_for("scim_config", org=org)).removesuffix("/ServiceProviderConfig")


@router.get("/v2/ServiceProviderConfig", name="scim_config")
async def service_provider_config(
    org: str,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> dict[str, object]:
    await service.authorize(user, org)
    return discovery.configuration()


@router.get("/v2/ResourceTypes")
async def resource_types(
    org: str, service: FromDishka[ScimService], user: FromDishka[AuthenticatedUser]
) -> dict[str, object]:
    await service.authorize(user, org)
    entries = discovery.resource_types()
    return _list(entries, len(entries))


@router.get("/v2/ResourceTypes/{resource_id}")
async def resource_type_detail(
    org: str,
    resource_id: str,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> dict[str, object]:
    await service.authorize(user, org)
    return discovery.discovery_detail(discovery.resource_types(), resource_id)


@router.get("/v2/Schemas")
async def schemas(
    org: str, service: FromDishka[ScimService], user: FromDishka[AuthenticatedUser]
) -> dict[str, object]:
    await service.authorize(user, org)
    entries = discovery.schemas()
    return _list(entries, len(entries))


@router.get("/v2/Schemas/{schema_id}")
async def schema_detail(
    org: str,
    schema_id: str,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> dict[str, object]:
    await service.authorize(user, org)
    return discovery.discovery_detail(discovery.schemas(), schema_id)


@router.get("/v2/{resource}")
async def list_resources(
    request: Request,
    org: str,
    resource: Resource,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
    start_index: Annotated[int, Query(alias="startIndex", le=2**63 - 1)] = 1,
    count: int = MAX_PAGE,
    filter_expression: Annotated[str | None, Query(alias="filter")] = None,
    attributes: str | None = None,
    excluded: Annotated[str | None, Query(alias="excludedAttributes")] = None,
) -> dict[str, object]:
    if "sortBy" in request.query_params or "sortOrder" in request.query_params:
        raise invalid("Sorting is not supported")
    projection = Projection.parse(attributes, excluded)
    start = max(start_index, 1)
    total, rows = await service.page(
        user,
        org,
        resource,
        parse_filter(resource, filter_expression),
        start,
        min(max(count, 0), MAX_PAGE),
        include_members=projection.includes("members"),
    )
    base = _base(request, org)
    return _list([_render(row, resource, base, projection) for row in rows], total, start)


@router.get("/v2/{resource}/{resource_id}")
async def get_resource(
    request: Request,
    org: str,
    resource: Resource,
    resource_id: UUID,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
    attributes: str | None = None,
    excluded: Annotated[str | None, Query(alias="excludedAttributes")] = None,
) -> dict[str, object]:
    projection = Projection.parse(attributes, excluded)
    row = await service.get(
        user,
        org,
        resource,
        resource_id,
        include_members=projection.includes("members"),
    )
    return _render(row, resource, _base(request, org), projection)


@router.post("/v2/{resource}", status_code=201)
async def create_resource(
    request: Request,
    org: str,
    resource: Resource,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> Response:
    row = await service.create(user, org, resource, await _body(request))
    base = _base(request, org)
    return ScimResponse(
        _render(row, resource, base, Projection(set(), set())),
        status_code=201,
        headers={"Location": f"{base}/{resource}/{row['id']}"},
    )


@router.put("/v2/{resource}/{resource_id}")
async def replace_resource(
    request: Request,
    org: str,
    resource: Resource,
    resource_id: UUID,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> dict[str, object]:
    row = await service.update(user, org, resource, resource_id, await _body(request), patch=False)
    return _render(row, resource, _base(request, org), Projection(set(), set()))


@router.patch("/v2/{resource}/{resource_id}")
async def patch_resource(
    request: Request,
    org: str,
    resource: Resource,
    resource_id: UUID,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> dict[str, object]:
    row = await service.update(user, org, resource, resource_id, await _body(request), patch=True)
    return _render(row, resource, _base(request, org), Projection(set(), set()))


@router.delete(
    "/v2/{resource}/{resource_id}", status_code=204, response_class=Response, response_model=None
)
async def delete_resource(
    org: str,
    resource: Resource,
    resource_id: UUID,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> Response:
    await service.delete(user, org, resource, resource_id)
    return Response(status_code=204)


@router.put(
    "/users/{resource_id}/link/", status_code=204, response_class=Response, response_model=None
)
async def link_user(
    org: str,
    resource_id: UUID,
    body: LinkInput,
    service: FromDishka[ScimService],
    user: FromDishka[AuthenticatedUser],
) -> Response:
    await service.link(user, org, resource_id, body.user_id)
    return Response(status_code=204)
