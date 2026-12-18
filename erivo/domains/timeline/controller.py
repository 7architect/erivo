from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.timeline.models import TimelineOut, TimelineScope
from erivo.domains.timeline.service import TimelineService

router = APIRouter(route_class=DishkaRoute, tags=["timeline"])


@router.get("/projects/{org}/{project}/traces/{trace_id}/timeline/")
async def project_timeline(
    org: str,
    project: str,
    trace_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TimelineService],
    scope: TimelineScope = "project",
) -> TimelineOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.timeline(user, org, trace_id, scope=scope, project_ref=project)


@router.get("/organizations/{org}/traces/{trace_id}/timeline/")
async def organization_timeline(
    org: str,
    trace_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TimelineService],
) -> TimelineOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.timeline(user, org, trace_id, scope="organization")
