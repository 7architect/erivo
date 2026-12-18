from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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
    date_created: datetime = Field(alias="dateCreated")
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
