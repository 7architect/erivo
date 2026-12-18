from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

TimelineScope = Literal["project", "organization"]
TimelineKind = Literal["error", "transaction", "span", "log", "replay", "profile"]


class TimelineItem(BaseModel):
    key: str
    kind: TimelineKind
    id: str
    timestamp: datetime
    project_id: int
    project_slug: str
    title: str
    span_id: str | None = None
    parent_span_id: str | None = None
    parent_key: str | None = None
    issue_id: int | None = None
    transaction_id: UUID | None = None
    duration_ms: int | None = None
    level: str | None = None
    href: str


class ServiceNode(BaseModel):
    project_id: int
    project_slug: str


class ServiceEdge(BaseModel):
    source_project_id: int
    target_project_id: int
    count: int


class ServiceMap(BaseModel):
    nodes: list[ServiceNode]
    edges: list[ServiceEdge]


class TimelineOut(BaseModel):
    trace_id: UUID
    scope: TimelineScope
    items: list[TimelineItem]
    service_map: ServiceMap
    truncated: bool
