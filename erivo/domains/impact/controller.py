from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.impact.schemas import ImpactOut, ImpactQuery
from erivo.domains.impact.service import ImpactService

router = APIRouter(route_class=DishkaRoute, tags=["impact"])


@router.get("/issues/{issue_id}/impact/", response_model=ImpactOut)
@router.get("/organizations/{org}/issues/{issue_id}/impact/", response_model=ImpactOut)
async def issue_impact(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ImpactService],
    query: Annotated[ImpactQuery, Query()],
    org: str | None = None,
) -> ImpactOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.get(user, issue_id, query, org)
