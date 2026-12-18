from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from erivo.domains.telemetry.detectors import PerformanceInsight


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: int
    trace_id: UUID | None
    span_id: str | None
    name: str
    op: str | None
    status: str | None
    started_at: datetime = Field(alias="startedAt")
    duration_ms: int | None = Field(alias="durationMs")
    platform: str | None
    release: str | None
    environment: str | None
    tags: dict[str, Any]
    measurements: dict[str, Any]


class TransactionDetailOut(TransactionOut):
    parent_span_id: str | None = Field(alias="parentSpanId")
    spans: list[dict[str, Any]]
    payload: dict[str, Any]
    insights: list[PerformanceInsight] = Field(default_factory=list[PerformanceInsight])


class LogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: int
    timestamp: datetime
    level: str
    body: str
    trace_id: UUID | None = Field(alias="traceId")
    span_id: str | None = Field(alias="spanId")
    attributes: dict[str, Any]


class CheckInOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: int
    monitor_slug: str = Field(alias="monitorSlug")
    status: str
    duration_ms: int | None = Field(alias="durationMs")
    timestamp: datetime


class UserReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: int
    event_id: UUID | None = Field(alias="eventId")
    name: str | None
    email: str | None
    comments: str
    timestamp: datetime


type TraceScope = Literal["project", "organization"]


class TraceTransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    trace_id: UUID | None
    span_id: str | None
    parent_span_id: str | None = Field(alias="parentSpanId")
    name: str
    op: str | None
    status: str | None
    started_at: datetime = Field(alias="startedAt")
    duration_ms: int | None = Field(alias="durationMs")
    spans: list[dict[str, Any]]
    tags: dict[str, Any]
    project_slug: str
    project_name: str


class TraceDetailOut(BaseModel):
    trace_id: UUID
    transaction_count: int
    total_duration_ms: int
    transactions: list[TraceTransactionOut]


class TransactionSummaryItemOut(BaseModel):
    name: str
    count: int
    p50_ms: int | None
    p95_ms: int | None
    p99_ms: int | None
    error_rate: float


class TransactionSummaryOut(BaseModel):
    count: int
    p50_ms: int | None
    p95_ms: int | None
    p99_ms: int | None
    error_rate: float
    by_name: list[TransactionSummaryItemOut]


class ReplaySummaryOut(BaseModel):
    replay_id: UUID
    first_seen: datetime
    last_seen: datetime
    segment_count: int


class ReplaySegmentOut(BaseModel):
    kind: str
    segment_id: int
    timestamp: datetime
    payload: dict[str, Any]


class ReplayDetailOut(BaseModel):
    replay_id: UUID
    segments: list[ReplaySegmentOut]


class ProfileSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    transaction_id: UUID | None
    timestamp: datetime
    platform: str | None
    release: str | None
    environment: str | None


class ProfileOut(ProfileSummaryOut):
    payload: dict[str, Any]


class MetricPointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    metric_type: str
    name: str
    value: float
    unit: str | None


class MetricSummaryItemOut(BaseModel):
    name: str
    type: str
    unit: str | None
    count: int
    sum: float
    avg: float
    min: float
    max: float
    p50: float
    p95: float


class UptimeMonitorIn(BaseModel):
    slug: str
    name: str
    url: str
    interval_seconds: int = 300
    timeout_seconds: int = 10
    expected_status: int = 200
    is_active: bool = True


class UptimeMonitorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    slug: str
    name: str
    url: str
    interval_seconds: int
    timeout_seconds: int
    expected_status: int
    is_active: bool
    last_checked_at: datetime | None
    last_status: str | None
