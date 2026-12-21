import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    HttpUrl,
    model_validator,
)
from pydash import omit

from erivo.core.crypto import ENCRYPTED_PREFIX
from erivo.domains.alerts.integration_clients import JIRA_NUMERIC_ID, JIRA_PROJECT_KEY, JIRA_SITE

_INTEGRATION_FIELDS: dict[str, frozenset[str]] = {
    "jira": frozenset(
        {
            "jira_site",
            "jira_email",
            "jira_project_key",
            "jira_issue_type_id",
            "jira_recovery_transition_id",
        }
    ),
    "linear": frozenset({"linear_team_id", "linear_recovery_state_id"}),
    "pagerduty": frozenset(),
}


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID | None = None
    type: Literal["email", "webhook", "slack", "telegram", "jira", "linear", "pagerduty"]
    url: HttpUrl | None = None
    secret: str | None = None
    token: str | None = None
    chat_id: str | None = None
    to: str | None = None
    sender: str | None = Field(default=None, alias="from")
    jira_site: str | None = Field(default=None, pattern=f"^{JIRA_SITE}$")
    jira_email: str | None = Field(default=None, pattern=r"^[^@\s:]+@[^@\s:]+$", max_length=254)
    jira_project_key: str | None = Field(default=None, pattern=f"^{JIRA_PROJECT_KEY}$")
    jira_issue_type_id: str | None = Field(default=None, pattern=f"^{JIRA_NUMERIC_ID}$")
    jira_recovery_transition_id: str | None = Field(default=None, pattern=f"^{JIRA_NUMERIC_ID}$")
    linear_team_id: UUID | None = None
    linear_recovery_state_id: UUID | None = None

    @model_validator(mode="after")
    def validate_integration(self) -> "Action":
        fields = _INTEGRATION_FIELDS.get(self.type)
        if fields is None:
            if any(self.model_fields_set & keys for keys in _INTEGRATION_FIELDS.values()):
                raise ValueError("Integration settings do not belong to this alert channel")
            return self
        for key in sorted(fields):
            if getattr(self, key) is None:
                raise ValueError(f"{key} is required for {self.type}")
        if self.model_fields_set - fields - {"type", "id", "token"}:
            raise ValueError("Unexpected settings for this alert channel")
        if self.id is not None and "token" not in self.model_fields_set:
            return self  # Rule updates recover the ciphertext from the existing action.
        if (
            self.token is None
            or not re.fullmatch(r"[!-~]{1,2048}", self.token)
            or self.token.startswith(ENCRYPTED_PREFIX)
        ):
            raise ValueError("A valid integration token is required")
        return self


class IncidentCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator: Literal["gte", "lte"] = "gte"
    comparison: Literal["absolute", "difference", "percent_change"] = "absolute"
    recovery_threshold: FiniteFloat | None = None
    no_data: Literal["keep", "recover", "open"] = "keep"
    escalation_minutes: int | None = Field(default=None, ge=1, le=10080)
    notify_recovery: bool = True


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    kind: Literal["new_issue", "regression", "event_frequency", "metric", "uptime", "cron"]
    filters: dict[str, Any] = Field(default_factory=dict)
    actions: list[Action] = Field(min_length=1, max_length=10)
    cooldown: int = Field(default=1800, ge=1, le=86400)
    threshold: int = Field(default=10, ge=-(2**31), le=2**31 - 1)
    window_minutes: int = Field(default=5, ge=1, le=120)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_monitor_filters(self) -> "RuleIn":
        if self.kind in ("uptime", "cron") and self.filters:
            raise ValueError(
                f"{self.kind.capitalize()} rules apply to all monitors and do not support filters"
            )
        return self

    @model_validator(mode="after")
    def validate_incident_condition(self) -> "RuleIn":
        stateful = self.kind in {"event_frequency", "metric"}
        if "incident" in self.filters and not stateful:
            raise ValueError("Incident conditions require a frequency or metric rule")
        condition = IncidentCondition.model_validate(self.filters.get("incident", {}))
        if self.threshold < 0 and (not stateful or condition.comparison == "absolute"):
            raise ValueError("An absolute threshold cannot be negative")
        if self.threshold == 0 and not stateful:
            raise ValueError("This rule requires a positive threshold")
        recovery = condition.recovery_threshold
        if recovery is not None and (
            (condition.operator == "gte" and recovery >= self.threshold)
            or (condition.operator == "lte" and recovery <= self.threshold)
        ):
            raise ValueError("Recovery threshold must lie outside the triggering range")
        if self.kind == "metric" and self.filters.get("metric", "error_rate") not in (
            "transactions",
            "error_rate",
            "p50_ms",
            "p95_ms",
            "p99_ms",
        ):
            raise ValueError("Unknown transaction metric")
        return self


class RuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    name: str
    kind: str
    filters: dict[str, Any]
    actions: list[dict[str, Any]]
    cooldown: int
    threshold: int
    window_minutes: int
    is_active: bool

    def redacted(self) -> "RuleOut":
        return self.model_copy(
            update={
                "actions": [
                    {
                        **omit(action, *CHANNEL_CREDENTIALS),
                        "id": action_id(self.id, index, action),
                        "configured": [key for key in CHANNEL_CREDENTIALS if action.get(key)],
                    }
                    for index, action in enumerate(self.actions)
                ]
            }
        )


CHANNEL_CREDENTIALS = ("url", "secret", "token")


def action_id(rule_id: int, index: int, action: dict[str, Any]) -> str:
    return action["id"] if "id" in action else str(uuid5(NAMESPACE_URL, f"erivo:{rule_id}:{index}"))


class DeliveryOut(BaseModel):
    id: int
    rule_id: int | None
    rule_name: str | None
    status: str
    attempts: int
    error: str | None
    created_at: datetime
    payload: dict[str, Any]


UTCDateTime = Annotated[
    datetime,
    AfterValidator(lambda value: value.replace(tzinfo=UTC) if value.tzinfo is None else value),
]
IncidentStatus = Literal["open", "recovered"]
TransitionType = Literal["open", "recovered", "escalated"]


class IncidentEvaluation(BaseModel):
    at: UTCDateTime
    value: float | None = None
    previous_value: float | None = None
    compared_value: float | None = None
    users: int | None = None
    no_data: bool = False


class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    rule_id: int | None
    rule_name: str
    issue_id: int | None
    kind: Literal["event_frequency", "metric"]
    status: IncidentStatus
    opened_at: UTCDateTime
    recovered_at: UTCDateTime | None
    escalation_due_at: UTCDateTime | None
    evaluation: IncidentEvaluation


class IncidentTransitionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    type: TransitionType
    at: UTCDateTime
    reason: str
    evaluation: IncidentEvaluation


class IncidentDetailOut(IncidentOut):
    transitions: list[IncidentTransitionOut]
