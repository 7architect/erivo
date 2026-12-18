from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response

from erivo.api.pagination import set_links
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.investigation.schemas import InvestigationOut
from erivo.domains.investigation.service import InvestigationService

router = APIRouter(route_class=DishkaRoute, tags=["investigations"])


@router.get("/issues/{issue_id}/investigations/")
@router.get("/organizations/{org}/issues/{issue_id}/investigations/")
async def investigation_history(
    issue_id: int,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[InvestigationService],
    org: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
) -> list[InvestigationOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.history(user, issue_id, org, limit, cursor)
    set_links(request, response, page.previous, page.next, page.has_previous, page.has_next)
    return page.items


@router.post("/issues/{issue_id}/investigations/")
@router.post("/organizations/{org}/issues/{issue_id}/investigations/")
async def start_investigation(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[InvestigationService],
    org: str | None = None,
) -> InvestigationOut:
    user.require_scope("event:write", "event:admin")
    return await service.start(user, issue_id, org)
