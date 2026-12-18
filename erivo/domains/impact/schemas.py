from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, field_validator
from pydantic.alias_generators import to_camel

ImpactPeriod = Literal["24h", "7d", "14d", "30d"]
SimilarReason = Literal["same_culprit_and_exception", "same_title"]


class ImpactQuery(BaseModel):
    period: ImpactPeriod = "7d"
    end: AwareDatetime | None = None
    environment: (
        Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r"^[^\x00]+$")]
        | None
    ) = None

    @field_validator("end")
    @classmethod
    def normalize_end(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            end = value.astimezone(UTC).replace(microsecond=0)
        except OverflowError as exc:
            raise ValueError("End is outside the supported date range") from exc
        if end < datetime.min.replace(tzinfo=UTC) + timedelta(days=60):
            raise ValueError("End is outside the supported date range")
        return end


class ImpactModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)


class ImpactPoint(ImpactModel):
    start: datetime
    events: int


class ImpactValue(ImpactModel):
    value: str
    events: int


class ImpactTag(ImpactValue):
    key: str


class ImpactQuality(ImpactModel):
    scope: Literal["retainedOccurrences"] = "retainedOccurrences"
    stored_events: int
    identified_events: int | None
    payload_coverage: float | None
    users_partial: bool


class ImpactWindow(ImpactModel):
    start: datetime
    end: datetime
    events: int
    users: int | None
    series: list[ImpactPoint]
    releases: list[ImpactValue]
    environments: list[ImpactValue]
    browsers: list[ImpactValue]
    operating_systems: list[ImpactValue]
    top_tags: list[ImpactTag]
    quality: ImpactQuality


class SimilarIssue(ImpactModel):
    id: str
    short_id: str
    reason: SimilarReason


class ImpactOut(ImpactModel):
    current: ImpactWindow
    previous: ImpactWindow
    event_delta: int
    user_delta: int | None
    similar_issues: list[SimilarIssue]
