from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, StringConstraints


class ReleaseCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str = Field(min_length=1, max_length=200)
    projects: list[str] = Field(default_factory=list)
    ref: str | None = None
    date_released: datetime | None = Field(default=None, alias="dateReleased")


class ReleaseUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ref: str | None = None
    date_released: datetime | None = Field(default=None, alias="dateReleased")


class AssembleInput(BaseModel):
    checksum: str
    chunks: list[str] = Field(max_length=1024)
    projects: list[str] = Field(default_factory=list)
    version: str | None = None
    dist: str | None = None


class ProjectRefOut(BaseModel):
    id: int
    slug: str
    name: str


class ReleaseOut(BaseModel):
    version: str
    ref: str | None
    date_created: datetime | None = Field(alias="dateCreated")
    date_released: datetime | None = Field(alias="dateReleased")
    projects: list[ProjectRefOut]


class ReleaseHealthOut(BaseModel):
    sessions: int
    users: int
    errors: int
    aggregate_sessions: int = Field(alias="aggregateSessions")
    aggregate_crashed: int = Field(alias="aggregateCrashed")
    crash_free_sessions: float | None = Field(alias="crashFreeSessions")
    crash_free_users: float | None = Field(alias="crashFreeUsers")


class ReleaseDetailOut(ReleaseOut):
    health: ReleaseHealthOut | None


class ReleaseFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    sha1: str
    headers: dict[str, Any]
    dist: str


class ChunkOptionsOut(BaseModel):
    url: str = Field(alias="url")
    chunk_size: int = Field(alias="chunkSize")
    chunks_per_request: int = Field(alias="chunksPerRequest")
    max_file_size: int = Field(alias="maxFileSize")
    max_request_size: int = Field(alias="maxRequestSize")
    concurrency: int
    hash_algorithm: str = Field(alias="hashAlgorithm")
    compression: list[str]
    accept: list[str]


class DebugFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    debug_id: str
    arch: str
    file_format: str
    size: int


ReleaseDimension = Annotated[
    str, StringConstraints(min_length=1, max_length=512, pattern=r"^[^\x00]+$")
]
ProjectRef = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[^\x00]+$")]
HealthMetric = Literal["crashFreeSessions", "crashFreeUsers"]
HealthInterval = Literal["hour", "day"]
HealthDimension = Literal["environment", "platform"]


class ReleaseHealthQuery(BaseModel):
    project: ProjectRef
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    interval: HealthInterval = "day"
    environment: ReleaseDimension | None = None
    platform: ReleaseDimension | None = None
    compare: ReleaseDimension | None = None
    group_by: HealthDimension | None = Field(default=None, alias="groupBy")
    min_crash_free_sessions: float | None = Field(
        default=None, ge=0, le=100, alias="minCrashFreeSessions"
    )
    min_crash_free_users: float | None = Field(
        default=None, ge=0, le=100, alias="minCrashFreeUsers"
    )


class ReleaseHealthPoint(ReleaseHealthOut):
    bucket_start: datetime = Field(alias="bucketStart")


class ReleaseHealthGroup(BaseModel):
    value: str | None
    sessions: int
    users: int
    crash_free_sessions: float | None = Field(alias="crashFreeSessions")
    crash_free_users: float | None = Field(alias="crashFreeUsers")


class ReleaseAdoption(BaseModel):
    sessions: float | None
    users: float | None


class ReleaseHealthViolation(BaseModel):
    metric: HealthMetric
    actual: float
    threshold: float


class ReleaseHealthIssues(BaseModel):
    count: int
    issue_ids: list[int] = Field(alias="issueIds")


class ReleaseVersionHealth(BaseModel):
    version: str
    totals: ReleaseHealthOut
    series: list[ReleaseHealthPoint]
    groups: list[ReleaseHealthGroup] | None
    adoption: ReleaseAdoption
    violations: list[ReleaseHealthViolation]
    new_issues: ReleaseHealthIssues = Field(alias="newIssues")
    fixed_issues: ReleaseHealthIssues = Field(alias="fixedIssues")


class ReleaseHealthDelta(BaseModel):
    crash_free_sessions: float | None = Field(alias="crashFreeSessions")
    crash_free_users: float | None = Field(alias="crashFreeUsers")


class ReleaseHealthReport(BaseModel):
    start: datetime
    end: datetime
    interval: HealthInterval
    group_by: HealthDimension | None = Field(alias="groupBy")
    current: ReleaseVersionHealth
    comparison: ReleaseVersionHealth | None
    delta: ReleaseHealthDelta | None


class ReleaseDeployCreate(BaseModel):
    environment: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]+$"
        ),
    ]
    projects: list[ProjectRef] | None = Field(default=None, min_length=1, max_length=100)
    name: Annotated[str, StringConstraints(max_length=64, pattern=r"^[^\x00]*$")] | None = None
    url: HttpUrl | None = None
    date_started: AwareDatetime | None = Field(default=None, alias="dateStarted")
    date_finished: AwareDatetime | None = Field(default=None, alias="dateFinished")


class ReleaseDeployOut(BaseModel):
    id: str
    environment: str
    name: str | None
    url: str | None
    date_started: datetime | None = Field(alias="dateStarted")
    date_finished: datetime = Field(alias="dateFinished")
