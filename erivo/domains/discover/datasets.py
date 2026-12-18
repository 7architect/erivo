import re
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import DateTime, Float, Integer, Uuid
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import FromClause

from erivo.domains.issues.models import IssueOccurrence
from erivo.domains.telemetry.models import LogRecord, MetricPoint, Transaction

DatasetName = Literal["events", "transactions", "logs", "metrics"]
FieldKind = Literal["text", "integer", "number", "uuid", "datetime"]
KEY = re.compile(r"[\w.\-/:@]+", flags=re.ASCII)
BUCKETS = {"time.hour", "time.day"}


@dataclass(frozen=True, slots=True)
class Dataset:
    table: FromClause
    id_column: str
    time_column: str
    dimensions_column: str
    dimension_prefix: str
    fields: tuple[str, ...]
    defaults: tuple[str, ...]

    def column(self, field: str) -> ColumnElement[Any]:
        name = {"id": self.id_column, "timestamp": self.time_column}.get(field, field)
        return self.table.c[name]

    def field_kind(self, field: str) -> FieldKind:
        if field in BUCKETS:
            return "text"
        if field not in self.fields:
            prefix, _, key = field.partition(".")
            if prefix == self.dimension_prefix and KEY.fullmatch(key):
                return "text"
            raise ValueError(f"Unknown Discover field: {field}")
        column_type = self.column(field).type
        if isinstance(column_type, Uuid):
            return "uuid"
        if isinstance(column_type, Integer):
            return "integer"
        if isinstance(column_type, Float):
            return "number"
        if isinstance(column_type, DateTime):
            return "datetime"
        return "text"


DATASETS: dict[DatasetName, Dataset] = {
    "events": Dataset(
        IssueOccurrence.__table__,
        "event_id",
        "timestamp",
        "tags",
        "tag",
        (
            "id",
            "timestamp",
            "received_at",
            "issue_id",
            "level",
            "platform",
            "release",
            "environment",
        ),
        ("timestamp", "issue_id", "level", "environment"),
    ),
    "transactions": Dataset(
        Transaction.__table__,
        "id",
        "started_at",
        "tags",
        "tag",
        (
            "id",
            "timestamp",
            "received_at",
            "finished_at",
            "trace_id",
            "span_id",
            "parent_span_id",
            "name",
            "op",
            "status",
            "duration_ms",
            "platform",
            "release",
            "environment",
        ),
        ("timestamp", "name", "duration_ms", "status", "environment"),
    ),
    "logs": Dataset(
        LogRecord.__table__,
        "id",
        "timestamp",
        "attributes",
        "attr",
        ("id", "timestamp", "received_at", "level", "body", "trace_id", "span_id"),
        ("timestamp", "level", "body", "trace_id"),
    ),
    "metrics": Dataset(
        MetricPoint.__table__,
        "id",
        "timestamp",
        "attributes",
        "attr",
        (
            "id",
            "timestamp",
            "received_at",
            "name",
            "metric_type",
            "value",
            "unit",
            "trace_id",
            "span_id",
        ),
        ("timestamp", "name", "metric_type", "value", "unit"),
    ),
}
