from datetime import datetime
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Path, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator
from pydantic.alias_generators import to_camel

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.performance.events import utc
from erivo.domains.performance.models import RegressionStatus
from erivo.domains.performance.service import PerformanceService

router = APIRouter(route_class=DishkaRoute, tags=["performance"])


class PerformanceRegressionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, validate_by_name=True)

    id: int
    issue_id: int | None
    transaction: str
    environment: str | None
    status: RegressionStatus
    window_start: AwareDatetime
    window_end: AwareDatetime
    baseline_start: AwareDatetime
    current_p95_ms: int
    baseline_p95_ms: int
    current_count: int
    baseline_count: int
    confirmed_at: AwareDatetime | None
    recovered_at: AwareDatetime | None

    @field_validator(
        "window_start",
        "window_end",
        "baseline_start",
        "confirmed_at",
        "recovered_at",
        mode="before",
    )
    @classmethod
    def as_utc(cls, value: object) -> object:
        return utc(value) if isinstance(value, datetime) else value


@router.get("/projects/{org}/{project}/performance/regressions/")
async def list_performance_regressions(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[PerformanceService],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[PerformanceRegressionOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    rows = await service.regressions(user, org, project, limit)
    return [PerformanceRegressionOut.model_validate(row) for row in rows]


@router.put("/projects/{org}/{project}/performance/regressions/{regression_id}/confirm/")
async def confirm_performance_regression(
    org: str,
    project: str,
    regression_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[PerformanceService],
) -> PerformanceRegressionOut:
    user.require_scope("event:write", "event:admin")
    row = await service.confirm(user, org, project, regression_id)
    return PerformanceRegressionOut.model_validate(row)
