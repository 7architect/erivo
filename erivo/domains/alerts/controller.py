from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Path, Query

from erivo.domains.alerts.schemas import (
    DeliveryOut,
    IncidentDetailOut,
    IncidentOut,
    IncidentStatus,
    RuleIn,
    RuleOut,
)
from erivo.domains.alerts.service import AlertService
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(route_class=DishkaRoute, tags=["alerts"])


@router.get(
    "/projects/{org}/{project}/rules/",
    response_model=list[RuleOut],
)
async def list_rules(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> list[RuleOut]:
    user.require_scope("project:read", "project:write", "project:admin")
    rules = await service.list_rules(user, org, project)
    return [RuleOut.model_validate(rule).redacted() for rule in rules]


@router.post(
    "/projects/{org}/{project}/rules/",
    status_code=201,
    response_model=RuleOut,
)
async def create_rule(
    org: str,
    project: str,
    body: RuleIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> RuleOut:
    user.require_scope("project:write", "project:admin")
    rule = await service.create_rule(user, org, project, body)
    return RuleOut.model_validate(rule).redacted()


@router.get(
    "/projects/{org}/{project}/rules/{rule_id}/",
    response_model=RuleOut,
)
async def get_rule(
    org: str,
    project: str,
    rule_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> RuleOut:
    user.require_scope("project:read", "project:write", "project:admin")
    rule = await service.get_rule(user, org, project, rule_id)
    return RuleOut.model_validate(rule).redacted()


@router.put(
    "/projects/{org}/{project}/rules/{rule_id}/",
    response_model=RuleOut,
)
async def update_rule(
    org: str,
    project: str,
    rule_id: int,
    body: RuleIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> RuleOut:
    user.require_scope("project:write", "project:admin")
    rule = await service.update_rule(user, org, project, rule_id, body)
    return RuleOut.model_validate(rule).redacted()


@router.delete(
    "/projects/{org}/{project}/rules/{rule_id}/",
    status_code=204,
)
async def delete_rule(
    org: str,
    project: str,
    rule_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> None:
    user.require_scope("project:admin")
    await service.delete_rule(user, org, project, rule_id)


@router.get(
    "/projects/{org}/{project}/deliveries/",
    response_model=list[DeliveryOut],
)
async def list_deliveries(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> list[DeliveryOut]:
    user.require_scope("project:read", "project:write", "project:admin", "event:read")
    return await service.deliveries(user, org, project)


@router.post(
    "/projects/{org}/{project}/rules/{rule_id}/test/",
    response_model=dict[str, bool],
)
async def test_rule(
    org: str,
    project: str,
    rule_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> dict[str, bool]:
    user.require_scope("project:write", "project:admin")
    await service.test_rule(user, org, project, rule_id)
    return {"sent": True}


@router.get("/projects/{org}/{project}/incidents/")
async def list_incidents(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
    status: IncidentStatus | None = None,
    rule_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[IncidentOut]:
    user.require_scope("project:read", "project:write", "project:admin")
    return await service.list_incidents(user, org, project, status, rule_id, before, limit)


@router.get("/projects/{org}/{project}/incidents/{incident_id}/")
async def incident_detail(
    org: str,
    project: str,
    incident_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AlertService],
) -> IncidentDetailOut:
    user.require_scope("project:read", "project:write", "project:admin")
    return await service.get_incident(user, org, project, incident_id)
