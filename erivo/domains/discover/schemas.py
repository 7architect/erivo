from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Annotated, Literal, cast
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

from erivo.domains.discover.datasets import DATASETS, Dataset, DatasetName, FieldKind

PERIODS = {"1h": 1, "6h": 6, "24h": 24, "7d": 168, "14d": 336, "30d": 720}
MAX_OFFSET = 1000
MAX_TEXT = 1024
MAX_DIMENSIONS = 64
INT_MIN = -(2**63)
INT_MAX = 2**63 - 1
FIELD = Annotated[str, StringConstraints(min_length=1, max_length=128)]
InputValue = (
    Annotated[str, StringConstraints(max_length=512)] | StrictInt | StrictFloat | StrictBool
)
Scalar = str | int | float | bool | datetime | None
DATETIME: TypeAdapter[datetime] = TypeAdapter(AwareDatetime)


def _validate_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("NUL is not allowed in Discover text")
    value.encode("utf-8")  # Reject lone surrogates before sending to either database.
    return value


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class AbsoluteTime(StrictModel):
    start: AwareDatetime
    end: AwareDatetime

    @field_validator("start", "end", mode="before")
    @classmethod
    def require_date_string(cls, value: object) -> object:
        if not isinstance(value, (str, datetime)) or (isinstance(value, str) and "T" not in value):
            raise ValueError("Use ISO8601 with a time zone")
        return value

    @field_validator("start", "end")
    @classmethod
    def to_utc(cls, value: datetime) -> datetime:
        try:
            return value.astimezone(UTC)
        except OverflowError as exc:
            raise ValueError("Time is outside the UTC range") from exc

    @model_validator(mode="after")
    def check_range(self) -> "AbsoluteTime":
        if not timedelta() < self.end - self.start <= timedelta(days=30):
            raise ValueError("Time range must be positive and at most 30 days")
        return self


class RelativeTime(StrictModel):
    period: Literal["1h", "6h", "24h", "7d", "14d", "30d"]


class Predicate(StrictModel):
    field: FIELD
    op: Literal["eq", "ne", "contains", "gt", "gte", "lt", "lte", "exists", "not_exists"]
    value: InputValue | None = None

    def operand(self, kind: FieldKind) -> str | int | float | UUID | datetime | None:  # noqa: C901
        value = self.value
        if self.op in {"exists", "not_exists"}:
            if value is not None:
                raise ValueError(f"{self.op} does not accept a value")
            return None
        if self.op == "contains" and kind != "text":
            raise ValueError("contains requires a text field")
        if self.op in {"gt", "gte", "lt", "lte"} and kind not in {"integer", "number", "datetime"}:
            raise ValueError("Range operators require a numeric or datetime field")
        if kind == "text" and isinstance(value, str):
            return _validate_text(value)
        if kind == "integer" and type(value) is int and INT_MIN <= value <= INT_MAX:
            return value
        if kind == "number" and type(value) in {int, float}:
            if isinstance(value, int) and not INT_MIN <= value <= INT_MAX:
                raise ValueError("Integer operand out of range")
            if isinstance(value, (int, float)) and isfinite(value):
                return float(value)
        if kind == "uuid" and isinstance(value, str):
            return UUID(value)
        if kind == "datetime" and isinstance(value, str) and "T" in value:
            try:
                return DATETIME.validate_python(value).astimezone(UTC)
            except OverflowError as exc:
                raise ValueError("Datetime operand outside UTC range") from exc
        if isinstance(value, bool) and (self.field.startswith(("tag.", "attr."))):
            return "true" if value else "false"
        raise ValueError(f"Invalid operand for {self.field} ({kind})")


class FilterGroup(StrictModel):
    op: Literal["and", "or"]
    children: Annotated[list["FilterNode"], Field(min_length=2, max_length=8)]


FilterNode = Annotated[Predicate | FilterGroup, Field(discriminator="op")]
FilterGroup.model_rebuild()


class Aggregate(StrictModel):
    function: Literal["count", "count_unique", "sum", "avg", "min", "max"]
    field: FIELD | None = None

    @property
    def column(self) -> str:
        return f"{self.function}({self.field or ''})"

    def check_field(self, dataset: Dataset) -> None:
        if self.field is None:
            if self.function != "count":
                raise ValueError(f"{self.function} requires a field")
        else:
            kind = dataset.field_kind(self.field)
            if self.function not in {"count", "count_unique"} and kind not in {"integer", "number"}:
                raise ValueError(f"{self.function} requires a numeric field")


class DiscoverQuery(StrictModel):
    dataset: DatasetName
    time: AbsoluteTime | RelativeTime = Field(default_factory=lambda: RelativeTime(period="24h"))
    fields: Annotated[list[FIELD], Field(max_length=8)] = Field(default_factory=list)
    group_by: Annotated[list[FIELD], Field(max_length=4)] = Field(default_factory=list)
    aggregates: Annotated[list[Aggregate], Field(max_length=6)] = Field(
        default_factory=list[Aggregate]
    )
    filter: FilterNode | None = None
    compare: Literal["previous"] | AbsoluteTime | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 50
    offset: Annotated[int, Field(strict=True, ge=0, le=MAX_OFFSET)] = 0

    @field_validator("filter", mode="before")
    @classmethod
    def bound_tree(cls, value: object) -> object:
        stack = [(value, 1)]
        count = 0
        while stack:
            node, depth = stack.pop()
            count += 1
            if depth > 4 or count > 32:
                raise ValueError("Filters allow at most 4 levels and 32 nodes")
            if isinstance(node, dict) and isinstance(
                children := cast("dict[str, object]", node).get("children"), list
            ):
                children = cast("list[object]", children)
                if len(children) > 8:
                    raise ValueError("A filter group allows at most 8 children")
                stack.extend((child, depth + 1) for child in children)
        return value

    @model_validator(mode="after")
    def check_fields(self) -> "DiscoverQuery":
        dataset = DATASETS[self.dataset]
        if (self.aggregates and self.fields) or (self.group_by and not self.aggregates):
            raise ValueError("Use fields for raw rows, or group_by with aggregates")
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("Duplicate Discover columns")
        for field in self.fields + self.group_by:
            dataset.field_kind(field)
        for aggregate in self.aggregates:
            aggregate.check_field(dataset)
        self._check_filter(self.filter, dataset)
        if self.compare == "previous" and isinstance(self.time, AbsoluteTime):
            self.previous(self.time)
        return self

    @staticmethod
    def _check_filter(node: FilterNode | None, dataset: Dataset) -> None:
        if isinstance(node, FilterGroup):
            for child in node.children:
                DiscoverQuery._check_filter(child, dataset)
        elif node is not None:
            node.operand(dataset.field_kind(node.field))

    @staticmethod
    def previous(time: AbsoluteTime) -> AbsoluteTime:
        try:
            return AbsoluteTime(start=time.start - (time.end - time.start), end=time.start)
        except OverflowError as exc:
            raise ValueError("Previous window is outside the UTC range") from exc

    @property
    def columns(self) -> list[str]:
        if self.aggregates:
            return [*self.group_by, *(aggregate.column for aggregate in self.aggregates)]
        return self.fields or list(DATASETS[self.dataset].defaults)


class DiscoverRow(BaseModel):
    id: str | None = None
    values: dict[str, Scalar]


class DiscoverPage(BaseModel):
    start: datetime
    end: datetime
    rows: list[DiscoverRow]
    has_more: bool


class DiscoverResult(BaseModel):
    columns: list[str]
    current: DiscoverPage
    comparison: DiscoverPage | None


class DiscoverDetail(BaseModel):
    dataset: DatasetName
    id: str
    values: dict[str, Scalar]
    dimensions: dict[str, Scalar]
    payload_available: bool | None


class SavedQueryIn(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    query: DiscoverQuery

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _validate_text(value)


class SavedQueryOut(SavedQueryIn):
    id: int
    created_at: datetime
