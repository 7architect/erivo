from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from erivo.domains.autofix.cluster_schemas import KubernetesIn, KubernetesOut
from erivo.domains.autofix.clusters import AutoFixClusters
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(route_class=DishkaRoute, tags=["autofix"])
PATH = "/projects/{org}/{project}/autofix/kubernetes/"


@router.get(PATH)
async def autofix_cluster(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AutoFixClusters],
) -> KubernetesOut:
    user.require_scope("project:read", "project:write", "project:admin")
    return await service.get(user, org, project)


@router.put(PATH)
async def connect_autofix_cluster(
    org: str,
    project: str,
    body: KubernetesIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AutoFixClusters],
) -> KubernetesOut:
    user.require_scope("project:admin")
    return await service.connect(user, org, project, body)
