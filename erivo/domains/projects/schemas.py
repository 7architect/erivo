from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

DEFAULT_FINGERPRINT = "{{ default }}"
GROUPING_RULE_KEYS = ("stacktrace_rules", "fingerprint_rules")


def _validate_rule_text(value: str) -> str:
    if not value.strip() or "\0" in value:
        raise ValueError("Rule strings cannot be blank or contain NUL")
    return value


RuleText = Annotated[str, Field(min_length=1, max_length=128), AfterValidator(_validate_rule_text)]


class RuleMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="after")
    def require_selectors(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in self.model_fields_set
        ):
            raise ValueError("Specify at least one selector and omit unused selectors")
        return self


class FrameMatch(RuleMatch):
    path: RuleText | None = None
    module: RuleText | None = None
    function: RuleText | None = None


class StacktraceMatch(FrameMatch):
    platform: RuleText | None = None


class FingerprintMatch(RuleMatch):
    platform: RuleText | None = None
    exception_type: RuleText | None = None
    message: RuleText | None = None
    frame: FrameMatch | None = None


class StacktraceRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    match: StacktraceMatch
    action: Literal["exclude", "in_app", "not_in_app"]


class FingerprintRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    match: FingerprintMatch
    fingerprint: list[RuleText] = Field(min_length=1, max_length=8)

    @field_validator("fingerprint")
    @classmethod
    def limit_default_expansion(cls, value: list[str]) -> list[str]:
        if value.count(DEFAULT_FINGERPRINT) > 1:
            raise ValueError("Only one {{ default }} entry is allowed")
        return value


class GroupingRules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    stacktrace_rules: list[StacktraceRule] = Field(
        default_factory=list[StacktraceRule], max_length=20
    )
    fingerprint_rules: list[FingerprintRule] = Field(
        default_factory=list[FingerprintRule], max_length=20
    )

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> Self:
        return cls.model_validate(
            {key: settings[key] for key in GROUPING_RULE_KEYS if key in settings}
        )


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
        if settings is None:
            return None
        if settings.get("grouping", "default") not in (
            "default",
            "stack_message",
        ):
            raise ValueError('settings.grouping must be "default" or "stack_message"')
        GroupingRules.from_settings(settings)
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
    assignee_user_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    assignee_team_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_assignee(self) -> "OwnershipIn":
        if (self.assignee_user_id is None) == (self.assignee_team_id is None):
            raise ValueError("Exactly one assignee is required")
        return self


class OwnershipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    matcher: str
    pattern: str
    assignee_user_id: int | None = None
    assignee_team_id: int | None = None
    is_active: bool
    source: str | None = None


class ProjectWithKeysOut(ProjectOut):
    keys: list[KeyOut]


class CommitOut(BaseModel):
    ref: str
    url: str | None = None
    author: str | None = None
    message: str | None = None
    date: str | None = None
