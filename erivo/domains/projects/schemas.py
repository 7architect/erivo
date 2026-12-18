from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    platform: str | None = None


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    platform: str | None = None
    settings: dict[str, Any] | None = None
    is_active: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("settings")
    @classmethod
    def validate_grouping(cls, settings: dict[str, Any] | None) -> dict[str, Any] | None:
        if settings is not None and settings.get("grouping", "default") not in (
            "default",
            "stack_message",
        ):
            raise ValueError('settings.grouping must be "default" or "stack_message"')
        return settings


class KeyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = "Default"
    is_active: bool = True
    rate_limit_count: int = Field(default=0, ge=0)
    rate_limit_window: int = Field(default=60, ge=1)


class KeyDsnOut(BaseModel):
    public: str


class KeyRateLimitOut(BaseModel):
    count: int
    window: int


class KeyOut(BaseModel):
    id: str
    public: str
    name: str
    is_active: bool = Field(alias="isActive")
    dsn: KeyDsnOut
    rate_limit: KeyRateLimitOut = Field(alias="rateLimit")


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    slug: str
    name: str
    platform: str | None
    issue_counter: int
    retention_days: int | None
    settings: dict[str, Any]
    is_active: bool
    created_at: datetime


class OwnershipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    matcher: Literal["transaction", "path", "culprit", "title", "tag"]
    pattern: str = Field(min_length=1, max_length=500)
    assignee_user_id: int
    is_active: bool = True


class OwnershipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    matcher: str
    pattern: str
    assignee_user_id: int
    is_active: bool


class ProjectWithKeysOut(ProjectOut):
    keys: list[KeyOut]


class CommitOut(BaseModel):
    ref: str
    url: str | None = None
    author: str | None = None
    message: str | None = None
    date: str | None = None
