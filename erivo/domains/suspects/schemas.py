from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator


class Evidence(BaseModel):
    path: str
    match: Literal["line", "near_line", "path", "suffix"]


class ChangeRequest(BaseModel):
    number: int
    title: str | None = None
    url: str


class Suspect(BaseModel):
    sha: str
    url: str
    author: str | None = None
    author_login: str | None = None
    message: str | None = None
    date: str | None = None
    score: int
    evidence: list[Evidence]
    change_request: ChangeRequest | None = None


class SuspectsOut(BaseModel):
    status: Literal["ok", "unconfigured", "no_stack", "unavailable"]
    event_id: UUID | None = None
    release: str | None = None
    basis: Literal["release", "branch"] | None = None
    partial: bool = False
    candidates: list[Suspect] = Field(default_factory=list[Suspect])


Owner = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]
UserId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
TeamRef = Annotated[str, StringConstraints(pattern=r"^team:[1-9][0-9]{0,18}$")]
OwnerTarget = UserId | TeamRef


class CodeownersIn(BaseModel):
    owners: dict[Owner, OwnerTarget] = Field(default_factory=dict, max_length=250)

    @field_validator("owners")
    @classmethod
    def validate_team_ids(cls, owners: dict[Owner, OwnerTarget]) -> dict[Owner, OwnerTarget]:
        for target in owners.values():
            if isinstance(target, str) and int(target[5:]) > 2**63 - 1:
                raise ValueError("Team ID is too large")
        return owners


class CodeownersApply(CodeownersIn):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class CodeownersAssignment(BaseModel):
    line: int
    pattern: str
    assignee_user_id: int | None = None
    assignee_team_id: int | None = None


class CodeownersWarning(BaseModel):
    line: int
    code: Literal["unsupported_pattern", "unmapped_owner", "ambiguous_owner", "invalid_member"]
    owners: list[str] = Field(default_factory=list)


class CodeownersPreview(BaseModel):
    source: str
    rules: list[CodeownersAssignment]
    warnings: list[CodeownersWarning]
    revision: str | None = None
    disable_rule_ids: list[int] = Field(default_factory=list[int])


class CodeownersApplied(BaseModel):
    rule_ids: list[int]
    disabled_rule_ids: list[int]
