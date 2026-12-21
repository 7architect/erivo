import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby, pairwise
from typing import ClassVar, Literal, cast

from pydantic import BaseModel, Field
from sqlglot import TokenType
from sqlglot.dialects.postgres import Postgres
from sqlglot.errors import TokenError

# Same starting thresholds as Sentry's transaction detectors. Count and total time
# together avoid reporting short batches or noise from sub-millisecond queries.
_N_PLUS_ONE_COUNT = 5
_N_PLUS_ONE_US = 50_000
_SLOW_SQL_US = 1_000_000
_MAX_SQL_LENGTH = 8192
_MAX_INSIGHTS = 20
_SQL_COMMANDS = frozenset({"select", "insert", "update", "delete", "replace", "merge", "with"})


# SDKs supply mixed SQL dialects and driver placeholders rather than a DB connection.
# PostgreSQL's lexer handles nested comments and dollar strings; also accept MySQL
# identifier quotes. Driver bind markers are normalized only at lexer token boundaries.
class _TelemetryTokenizer(Postgres.Tokenizer):
    IDENTIFIERS: ClassVar[list[str | tuple[str, str]]] = ['"', "`"]
    STRING_ESCAPES: ClassVar[list[str]] = ["'", "\\"]


_BIND = re.compile(r"\$[0-9]+|\?[0-9]*|%s|%\(\w+\)s|:[^\W\d]\w*|@[A-Za-z_]\w*")
_LITERAL_TYPES = frozenset(
    {
        TokenType.NUMBER,
        TokenType.STRING,
        TokenType.BIT_STRING,
        TokenType.HEX_STRING,
        TokenType.BYTE_STRING,
        TokenType.NATIONAL_STRING,
        TokenType.NATIONAL_RAW_STRING,
        TokenType.RAW_STRING,
        TokenType.HEREDOC_STRING,
        TokenType.UNICODE_STRING,
        TokenType.TRUE,
        TokenType.FALSE,
        TokenType.PLACEHOLDER,
    }
)


class PerformanceInsight(BaseModel):
    type: Literal["n_plus_one", "slow_sql"]
    query: str
    span_ids: list[str] = Field(serialization_alias="spanIds")
    duration_ms: float = Field(serialization_alias="durationMs")


@dataclass(frozen=True, slots=True)
class _QuerySpan:
    id: str
    parent_id: str | None
    query: str
    start: int
    end: int

    @property
    def duration(self) -> int:
        return self.end - self.start


def detect_performance_insights(spans: Sequence[object]) -> list[PerformanceInsight]:
    ids: Counter[str] = Counter()
    queries: list[_QuerySpan] = []
    for item in spans:
        if not isinstance(item, dict):
            continue
        span = cast(dict[str, object], item)
        span_id = span.get("span_id")
        if not isinstance(span_id, str) or not span_id:
            continue
        ids[span_id] += 1
        if query := _query_span(span, span_id):
            queries.append(query)

    insights: list[PerformanceInsight] = []
    siblings: dict[str, list[_QuerySpan]] = defaultdict(list)
    for span in queries:
        if ids[span.id] != 1:
            continue  # Evidence IDs must refer to an unambiguous stored span.
        if span.duration >= _SLOW_SQL_US:
            insights.append(
                PerformanceInsight(
                    type="slow_sql",
                    query=span.query,
                    span_ids=[span.id],
                    duration_ms=span.duration / 1000,
                )
            )
        if span.parent_id:
            siblings[span.parent_id].append(span)

    for group in siblings.values():
        insights.extend(_n_plus_one(group))
    insights.sort(key=lambda hint: (-hint.duration_ms, hint.type, hint.span_ids[0]))
    return insights[:_MAX_INSIGHTS]


def _n_plus_one(spans: list[_QuerySpan]) -> Iterator[PerformanceInsight]:
    ordered = sorted(spans, key=lambda span: (span.start, span.end, span.id))
    overlapping: set[str] = set()
    latest_end = ordered[0].end
    for previous, current in pairwise(ordered):
        if current.start < latest_end:
            overlapping.update((previous.id, current.id))
        latest_end = max(latest_end, current.end)

    source: _QuerySpan | None = None
    for query, matching in groupby(ordered, key=lambda span: span.query):
        run = list(matching)
        duration = sum(span.duration for span in run)
        # A distinct preceding SELECT with the same parent is the "1". The "N"
        # must form a contiguous serial run among the parent's observed SQL spans.
        if (
            source is not None
            and source.query.startswith("select ")
            and source.id not in overlapping
            and query.startswith("select ")
            and len(run) >= _N_PLUS_ONE_COUNT
            and duration >= _N_PLUS_ONE_US
            and not any(span.id in overlapping for span in run)
        ):
            yield PerformanceInsight(
                type="n_plus_one",
                query=query,
                span_ids=[span.id for span in run],
                duration_ms=duration / 1000,
            )
        source = run[-1]


def _query_span(span: dict[str, object], span_id: str) -> _QuerySpan | None:
    op = span.get("op")
    if not isinstance(op, str) or (op != "db" and not op.startswith("db.")):
        return None
    if op.startswith(("db.connection", "db.cursor", "db.redis")) or _is_cached(span):
        return None
    start = _timestamp_us(span.get("start_timestamp"))
    end = _timestamp_us(span.get("timestamp"))
    if start is None or end is None or end <= start:
        return None
    data = span.get("data")
    statement = span.get("description")
    if isinstance(data, dict):
        fields = cast(dict[str, object], data)
        for key in ("db.query.text", "db.statement"):
            candidate = fields.get(key)
            if isinstance(candidate, str) and candidate:
                statement = candidate
                break
    if not isinstance(statement, str) or (query := _normalize_sql(statement)) is None:
        return None
    parent = span.get("parent_span_id")
    return _QuerySpan(span_id, parent if isinstance(parent, str) else None, query, start, end)


def _is_cached(span: dict[str, object]) -> bool:
    for key in ("data", "tags"):
        values = span.get(key)
        if isinstance(values, dict):
            cached = cast(dict[str, object], values).get("cached")
            if cached is True or (isinstance(cached, str) and cached.lower() == "true"):
                return True
    return False


def _timestamp_us(value: object) -> int | None:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            value = parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    # Stay within the datetime range; this also rejects NaN, infinity and absurd integers.
    if not -62_135_596_800 <= value <= 253_402_300_799:
        return None
    return round(value * 1_000_000)


def _sql_tokens(sql: str) -> Iterator[str]:
    tokens = _TelemetryTokenizer().tokenize(sql)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.token_type in {TokenType.UNKNOWN, TokenType.HINT} or any(
            comment.startswith(("+", "!", "M!")) for comment in token.comments
        ):
            raise ValueError("Unsupported SQL token or executable comment")
        if token.token_type in _LITERAL_TYPES and token.token_type != TokenType.PLACEHOLDER:
            yield "?"
            continue
        if token.token_type == TokenType.IDENTIFIER:
            yield sql[token.start : token.end + 1]
            continue
        # A driver parameter may consist of several adjacent SQLGlot tokens.
        # Never inspect text inside string literals or quoted identifiers.
        if match := _BIND.match(sql, token.start):
            end = match.end()
            while index < len(tokens) and tokens[index].end < end:
                index += 1
            if tokens[index - 1].end == end - 1:
                yield "?"
                continue
            raise ValueError("Unsupported SQL parameter")
        yield " ".join(sql[token.start : token.end + 1].lower().split())


def _normalize_sql(sql: str) -> str | None:
    if len(sql) > _MAX_SQL_LENGTH or sql.rstrip().endswith(("...", "…")):
        return None
    try:
        tokens = list(_sql_tokens(sql))
    except (ValueError, TokenError):
        return None
    if tokens and tokens[-1] == ";":
        tokens.pop()
    if len(tokens) < 2 or tokens[0] not in _SQL_COMMANDS or tokens[-1] == "." or ";" in tokens:
        return None
    parts = [tokens[0]]
    for previous, token in pairwise(tokens):
        if previous not in {"(", "."} and token not in {")", ".", ","}:
            parts.append(" ")
        parts.append(token)
    return "".join(parts)


@dataclass(frozen=True, slots=True)
class PerformanceFinding:
    kind: str
    signature: str
    anchor: str
    span_ids: tuple[str, ...]
    duration_ms: float
    size_bytes: int | None = None


_SPAN_ID = re.compile(r"[0-9a-f]{16}", re.I | re.ASCII)
_HTTP_RESPONSE_SIZE = (
    "http.response.body.size",
    "http.response_content_length",
    "http.response_content_length_uncompressed",
    "http.decoded_response_content_length",
    "http.response.transfer_size",
    "Encoded Body Size",
    "Decoded Body Size",
    "Transfer Size",
)


def detect_performance_findings(
    spans: Sequence[object], *, started_at: datetime, measurements: dict[str, object]
) -> list[PerformanceFinding]:
    # Use the same SQL rules as transaction detail, but group N+1 by its parent
    # rather than the first repeated span, which can change when a span arrives late.
    candidates: list[dict[str, object]] = []
    for item in spans:
        if not isinstance(item, dict):
            continue
        span = cast(dict[str, object], item)
        span_id = span.get("span_id")
        if isinstance(span_id, str) and _SPAN_ID.fullmatch(span_id):
            candidates.append(span | {"span_id": span_id.lower()})
    counts = Counter(cast(str, span["span_id"]) for span in candidates)
    unique = {
        cast(str, span["span_id"]): span
        for span in candidates
        if counts[cast(str, span["span_id"])] == 1
    }
    findings: list[PerformanceFinding] = []
    for insight in detect_performance_insights(list(unique.values())):
        anchor = insight.span_ids[0]
        if insight.type == "n_plus_one":
            parent = unique[anchor].get("parent_span_id")
            if isinstance(parent, str) and _SPAN_ID.fullmatch(parent):
                anchor = parent.lower()
        findings.append(
            PerformanceFinding(
                insight.type,
                insight.query,
                anchor,
                tuple(insight.span_ids[:32]),
                insight.duration_ms,
            )
        )

    measurement = measurements.get("fcp")
    fcp = cast(dict[str, object], measurement) if isinstance(measurement, dict) else {}
    fcp_ms = fcp.get("value")
    if (
        not isinstance(fcp_ms, (int, float))
        or isinstance(fcp_ms, bool)
        or not 0 < fcp_ms <= 600_000
        or fcp.get("unit") not in (None, "millisecond")
    ):
        fcp_ms = None
    for span_id, span in unique.items():
        findings.extend(_network_findings(span_id, span, started_at, fcp_ms))
    findings.sort(key=lambda hit: (-hit.duration_ms, hit.kind, hit.anchor))
    return findings[:_MAX_INSIGHTS]


def _network_findings(
    span_id: str, span: dict[str, object], started_at: datetime, fcp_ms: float | None
) -> Iterator[PerformanceFinding]:
    op = span.get("op")
    if not isinstance(op, str):
        return
    http = op in {"http", "http.client"} or op.startswith("http.client.")
    resource = op.startswith("resource.")
    if not http and not resource:
        return
    start = _timestamp_us(span.get("start_timestamp"))
    end = _timestamp_us(span.get("timestamp"))
    if start is None or end is None or end <= start:
        return
    raw = span.get("data")
    data = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
    if _is_cached(span) or data.get("http.request.prefetch") in (True, "true"):
        return
    duration = (end - start) / 1_000
    # Keep URLs and bodies out of issue evidence and fingerprints. Match HTTP
    # operations by method (low cardinality) within the transaction in the service.
    method = data.get("http.request.method", data.get("http.method"))
    signature = method if isinstance(method, str) and method in _HTTP_METHODS else "http"
    if http and duration >= 2_000:
        yield PerformanceFinding("slow_http", signature, span_id, (span_id,), duration)
    for key in _HTTP_RESPONSE_SIZE:
        size = data.get(key)
        if isinstance(size, str) and size.isascii() and size.isdecimal() and len(size) <= 16:
            size = int(size)
        if isinstance(size, int) and not isinstance(size, bool) and (1 << 20) <= size < (1 << 53):
            yield PerformanceFinding(
                "large_http_payload", signature, span_id, (span_id,), duration, size
            )
            break
    # Explicit browser evidence is sufficient without a page timing; when FCP
    # is present, reject assets after first paint or too short to contribute.
    if (
        resource
        and data.get("resource.render_blocking_status") in ("blocking", "render-blocking")
        and duration >= 100
        and (
            fcp_ms is None
            or (
                end <= round(started_at.timestamp() * 1_000_000 + fcp_ms * 1_000)
                and duration >= fcp_ms / 5
            )
        )
    ):
        yield PerformanceFinding("render_blocking", "resource", span_id, (span_id,), duration)


_HTTP_METHODS = frozenset(
    {"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"}
)
