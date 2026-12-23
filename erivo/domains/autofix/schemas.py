from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from erivo.core.crypto import ENCRYPTED_PREFIX

AutoFixMode = Literal["disabled", "analyze", "suggest", "draft_pr"]
AutoFixProvider = Literal["openai", "anthropic", "openrouter", "compatible"]
Harness = Literal["native", "hermes"]
Verification = Literal["static", "runner", "ci"]


class _Settings(BaseModel):
    version: int = Field(ge=0, strict=True)
    mode: AutoFixMode
    provider: AutoFixProvider
    model: str = Field(max_length=200, pattern=r"^[a-zA-Z0-9_./:+-]*$")
    harness: Harness = "native"
    verification: Verification = "static"
    profile: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9_.-]*$")
    consent: bool = Field(strict=True)


class AutoFixSettingsIn(_Settings):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    compatible_url: str | None = None
    api_key: SecretStr | None = Field(default=None, max_length=4096, repr=False)

    @field_validator("api_key")
    @classmethod
    def check_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            key = value.get_secret_value()
            if key.startswith(ENCRYPTED_PREFIX) or any(not 33 <= ord(ch) <= 126 for ch in key):
                raise ValueError("Invalid API key")
        return value


class AutoFixSettingsOut(_Settings):
    has_api_key: bool
    profiles: list[str]
    github_bound: bool
    gateway_ready: bool
    compatible_url: str | None


class AutoFixRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    issue_id: int
    trigger: str
    attempt: int
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    reason: str | None
    summary: str | None
    pr_url: str | None
    patch: str | None = None
    base_sha: str | None = None
    harness: Harness | None = None
    model: str | None = None
    mode: AutoFixMode | None = None
    verification: Verification | None = None
    check_status: Literal["not_run", "passed", "failed", "pending_ci"] | None = None
    created_at: datetime
    finished_at: datetime | None

    @field_validator("created_at", "finished_at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class AutoFixHistoryOut(BaseModel):
    items: list[AutoFixRunOut]
    mode: AutoFixMode
    can_start: bool
