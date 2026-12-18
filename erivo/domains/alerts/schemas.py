from datetime import datetime
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator
from pydash import omit


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID | None = None
    type: Literal["email", "webhook", "slack", "telegram"]
    url: HttpUrl | None = None
    secret: str | None = None
    token: str | None = None
    chat_id: str | None = None
    to: str | None = None
    sender: str | None = Field(default=None, alias="from")


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    kind: Literal["new_issue", "regression", "event_frequency", "metric", "uptime"]
    filters: dict[str, Any] = Field(default_factory=dict)
    actions: list[Action] = Field(min_length=1, max_length=10)
    cooldown: int = Field(default=1800, ge=1, le=86400)
    threshold: int = Field(default=10, ge=1)
    window_minutes: int = Field(default=5, ge=1, le=120)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_uptime_filters(self) -> "RuleIn":
        if self.kind == "uptime" and self.filters:
            raise ValueError("Uptime rules apply to all monitors and do not support filters")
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
