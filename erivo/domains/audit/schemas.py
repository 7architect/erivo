from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from erivo.domains.audit.models import AuditEvent, AuditField


class AuditDetail(BaseModel):
    fields: tuple[AuditField, ...] = ()
    role: Literal["owner", "manager", "member"] | None = None
    member_id: int | None = None
    is_private: bool | None = None


class AuditRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: int
    event: AuditEvent
    target_id: int
    project_id: int | None
    created_at: datetime
    detail: AuditDetail

    @field_validator("created_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class AuditLog(BaseModel):
    rows: list[AuditRow]
    options: list[AuditEvent]
