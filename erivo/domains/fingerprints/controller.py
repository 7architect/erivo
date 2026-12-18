from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from erivo.domains.fingerprints.schemas import FingerprintsOut, UnmergeIn, UnmergeOut
from erivo.domains.fingerprints.service import FingerprintsService
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(route_class=DishkaRoute, tags=["fingerprints"])


@router.get("/organizations/{org}/issues/{issue_id}/fingerprints/")
async def list_fingerprints(
    org: str,
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[FingerprintsService],
) -> FingerprintsOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.list_fingerprints(user, org, issue_id)


@router.post("/organizations/{org}/issues/{issue_id}/fingerprints/unmerge/")
async def unmerge_fingerprint(
    org: str,
    issue_id: int,
    body: UnmergeIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[FingerprintsService],
) -> UnmergeOut:
    user.require_scope("event:write", "event:admin")
    return await service.unmerge(user, org, issue_id, body)
