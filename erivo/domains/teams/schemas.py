from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

TeamSlug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
TeamName = Annotated[str, Field(min_length=1, max_length=100)]


class TeamCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: TeamSlug
    name: TeamName


class TeamUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: TeamSlug | None = None
    name: TeamName | None = None


class TeamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    slug: str
    name: str


class TeamMemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str


class ProjectPrivacyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    is_private: bool


class ProjectTeamsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    is_private: bool
    teams: list[TeamOut]
