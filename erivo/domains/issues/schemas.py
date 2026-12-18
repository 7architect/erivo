from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from erivo.domains.issues.repository import IssueWithProject


class IssueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    status: Literal["unresolved", "resolved", "ignored"] | None = None
    assigned_to: str | None = Field(default=None, alias="assignedTo")
    resolve_in_next_release: bool = Field(default_factory=bool, alias="resolveInNextRelease")
    ignore_until: AwareDatetime | None = Field(default=None, alias="ignoreUntil")

    @model_validator(mode="after")
    def validate_status_options(self) -> "IssueUpdate":
        if self.resolve_in_next_release and self.status != "resolved":
            raise ValueError("resolveInNextRelease requires status=resolved")
        if self.ignore_until is not None:
            if self.status != "ignored":
                raise ValueError("ignoreUntil requires status=ignored")
            self.ignore_until = self.ignore_until.astimezone(UTC)
        return self


class AssignedToOut(BaseModel):
    id: str
    type: str


class ProjectRefOut(BaseModel):
    id: str
    slug: str
    name: str


class IssueStatsOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    h24: list[list[int]] = Field(alias="24h")


class IssueOut(BaseModel):
    id: str
    short_id: str = Field(alias="shortId")
    title: str
    culprit: str
    level: str
    platform: str
    type: str
    metadata: dict[str, Any]
    status: str
    first_seen: datetime = Field(alias="firstSeen")
    last_seen: datetime = Field(alias="lastSeen")
    count: str
    user_count: int = Field(alias="userCount")
    first_release: str | None = Field(alias="firstRelease")
    last_release: str | None = Field(alias="lastRelease")
    assigned_to: AssignedToOut | None = Field(alias="assignedTo")
    project: ProjectRefOut
    stats: IssueStatsOut

    @classmethod
    def from_issue(
        cls,
        item: IssueWithProject,
        stats: list[tuple[datetime, int]] | None = None,
    ) -> "IssueOut":
        issue = item.issue
        assigned = (
            AssignedToOut(id=str(issue.assigned_to_user_id), type="user")
            if issue.assigned_to_user_id is not None
            else None
        )
        return cls(
            id=str(issue.id),
            shortId=f"{item.project_slug.upper()}-{issue.short_id}",
            title=issue.title,
            culprit=issue.culprit,
            level=issue.level,
            platform=issue.platform,
            type=issue.type,
            metadata=issue.meta,
            status=issue.status,
            firstSeen=issue.first_seen,
            lastSeen=issue.last_seen,
            count=str(issue.times_seen),
            userCount=issue.user_count,
            firstRelease=issue.first_release,
            lastRelease=issue.last_release,
            assignedTo=assigned,
            project=ProjectRefOut(
                id=str(issue.project_id),
                slug=item.project_slug,
                name=item.project_name,
            ),
            stats=IssueStatsOut.model_validate(
                {"24h": [[int(bucket.timestamp()), count] for bucket, count in (stats or [])]}
            ),
        )


class TagSummaryOut(BaseModel):
    key: str
    unique_values: int = Field(alias="uniqueValues")
    total_values: int = Field(alias="totalValues")


class TagValueOut(BaseModel):
    value: str
    times_seen: int = Field(alias="timesSeen")
    first_seen: datetime = Field(alias="firstSeen")
    last_seen: datetime = Field(alias="lastSeen")


class ViewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    query: str = Field(default="is:unresolved", max_length=4000)
    sort: Literal["date", "new", "freq", "user"] = "date"
    period: str | None = None
    project_slug: str | None = None
    project_slugs: list[str] | None = Field(default=None, max_length=100)
    environments: list[str] = Field(default_factory=list, max_length=100)
    shared: bool = False


class ViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    query: str
    sort: str
    period: str | None
    project_slug: str | None
    project_slugs: list[str]
    environments: list[str]
    shared: bool
    user_id: int


class IssueMergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: int
    sources: list[int] = Field(min_length=1, max_length=100)


class CommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=8192)


class CommentOut(BaseModel):
    id: int
    issue_id: int
    user_id: int | None
    author: str | None
    body: str
    created_at: datetime
