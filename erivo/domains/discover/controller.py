from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, HTTPException, Path, Request, Response
from starlette.types import Message

from erivo.domains.discover.datasets import DatasetName
from erivo.domains.discover.schemas import (
    INT_MAX,
    DiscoverDetail,
    DiscoverQuery,
    DiscoverResult,
    SavedQueryIn,
    SavedQueryOut,
)
from erivo.domains.discover.service import DiscoverService
from erivo.domains.identity.entities import AuthenticatedUser

MAX_BODY = 32 * 1024
SavedID = Annotated[int, Path(ge=1, le=INT_MAX)]


class DiscoverRoute(DishkaRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handler(request: Request) -> Response:
            if request.method not in {"POST", "PUT"}:
                return await handle(request)
            received = 0

            async def receive() -> Message:
                nonlocal received
                message = await request.receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > MAX_BODY:
                        raise HTTPException(413, "Discover request body exceeds 32 KiB")
                return message

            return await handle(Request(request.scope, receive))

        return handler


router = APIRouter(
    prefix="/projects/{org}/{project}/discover", route_class=DiscoverRoute, tags=["discover"]
)


@router.post("/query/")
async def query_discover(
    org: str,
    project: str,
    body: DiscoverQuery,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> DiscoverResult:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.query(user, org, project, body)


@router.get("/details/{dataset}/{item_id}/")
async def discover_detail(
    org: str,
    project: str,
    dataset: DatasetName,
    item_id: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> DiscoverDetail:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.detail(user, org, project, dataset, item_id)


@router.get("/saved-queries/")
async def list_saved_queries(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> list[SavedQueryOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.list_saved(user, org, project)


@router.post("/saved-queries/", status_code=201)
async def create_saved_query(
    org: str,
    project: str,
    body: SavedQueryIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> SavedQueryOut:
    user.require_scope("event:write", "event:admin")
    return await service.create_saved(user, org, project, body)


@router.get("/saved-queries/{query_id}/")
async def read_saved_query(
    org: str,
    project: str,
    query_id: SavedID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> SavedQueryOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.read_saved(user, org, project, query_id)


@router.put("/saved-queries/{query_id}/")
async def update_saved_query(
    org: str,
    project: str,
    query_id: SavedID,
    body: SavedQueryIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> SavedQueryOut:
    user.require_scope("event:write", "event:admin")
    return await service.update_saved(user, org, project, query_id, body)


@router.delete("/saved-queries/{query_id}/", status_code=204)
async def delete_saved_query(
    org: str,
    project: str,
    query_id: SavedID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[DiscoverService],
) -> None:
    user.require_scope("event:write", "event:admin")
    await service.delete_saved(user, org, project, query_id)
