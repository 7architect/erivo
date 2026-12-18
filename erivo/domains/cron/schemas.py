from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from erivo.domains.cron.schedule import CronConfig, utc

SLUG_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$"
DEFAULT_ENVIRONMENT = "production"
ENVIRONMENT_PATTERN = r"^[^\x00-\x1f\x7f]{1,64}$"


class CronMonitorIn(BaseModel):
    slug: str = Field(min_length=1, max_length=128, pattern=SLUG_PATTERN)
    name: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    environment: str = Field(default=DEFAULT_ENVIRONMENT, pattern=ENVIRONMENT_PATTERN)
    is_active: bool = True
    config: CronConfig | None = None


class CronMonitorOut(CronMonitorIn):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    status: Literal["unknown", "ok", "error"]
    config_source: Literal["sdk", "manual"]
    next_check_in_at: datetime | None
    last_check_in_at: datetime | None

    @field_validator("next_check_in_at", "last_check_in_at")
    @classmethod
    def as_utc(cls, value: datetime | None) -> datetime | None:
        return utc(value) if value is not None else None


class CronRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    check_in_id: UUID | None
    status: Literal["in_progress", "ok", "error", "missed", "timeout"]
    duration_ms: int | None
    started_at: datetime
    finished_at: datetime | None
    expected_at: datetime | None

    @field_validator("started_at", "finished_at", "expected_at")
    @classmethod
    def as_utc(cls, value: datetime | None) -> datetime | None:
        return utc(value) if value is not None else None
