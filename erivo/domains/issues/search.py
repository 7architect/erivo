import shlex
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, SQLColumnExpression, and_, exists, func, not_, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import type_coerce

from erivo.api.errors import DomainError
from erivo.domains.events.models import Event
from erivo.domains.issues.models import (
    DEFAULT_PRIORITY,
    Issue,
    IssueOccurrence,
    IssueTagValue,
    IssueTeamAssignment,
)
from erivo.domains.projects.repository import legacy_event_fallback_allowed


class IssueFilters(BaseModel):
    query: str = Field(default="is:unresolved", max_length=4000)
    project: list[str] | None = None
    environment: list[str] | None = None
    stats_period: str | None = Field(default=None, alias="statsPeriod")
    sort: Literal["date", "new", "freq", "user"] = "date"
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None

    @property
    def sort_column(self) -> InstrumentedAttribute[datetime] | InstrumentedAttribute[int]:
        return {
            "date": Issue.last_seen,
            "new": Issue.first_seen,
            "freq": Issue.times_seen,
            "user": Issue.user_count,
        }[self.sort]


@dataclass(frozen=True, slots=True)
class Term:
    key: str | None
    value: str
    negated: bool = False


def parse(query: str) -> tuple[Term, ...]:
    try:
        tokens = shlex.split(query)
    except ValueError as exc:
        raise DomainError(400, "invalid_query", str(exc)) from exc
    if len(tokens) > 50:
        raise DomainError(400, "invalid_query", "Too many terms")

    terms: list[Term] = []
    for token in tokens:
        negated = token.startswith("!")
        if negated:
            token = token[1:]
        key, separator, value = token.partition(":")
        terms.append(
            Term(
                key=key if separator else None,
                value=value if separator else key,
                negated=negated,
            )
        )
    return tuple(terms)


def match(
    column: SQLColumnExpression[Any],
    value: str,
    *,
    contains: bool = False,
) -> ColumnElement[bool]:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "%")
    if contains:
        escaped = f"%{escaped}%"
    if contains or "*" in value:
        return column.ilike(escaped, escape="\\")
    return column == value


def compile_terms(
    terms: tuple[Term, ...],
    user_id: int,
    *,
    environment: list[str] | None = None,
    since: datetime | None = None,
    sqlite: bool = False,
) -> ColumnElement[bool]:
    conditions: list[ColumnElement[bool]] = []
    event_terms: list[Term] = []
    tag_terms: list[Term] = []

    for term in terms:
        key = term.key
        value = term.value

        if key is None:
            condition = or_(
                match(Issue.title, value, contains=True),
                match(Issue.culprit, value, contains=True),
            )
        elif key == "is":
            condition = match(Issue.status, value)
        elif key == "priority":
            priority = func.coalesce(Issue.meta["priority"].as_string(), DEFAULT_PRIORITY)
            condition = match(priority, value)
        elif key == "assigned":
            condition = _assignee_condition(value, user_id)
        elif key in ("level", "platform", "release", "environment"):
            event_terms.append(term)
            continue
        else:
            tag_terms.append(term)
            continue
        conditions.append(_apply_negation(condition, term))

    if event_terms or tag_terms or environment:
        conditions.append(_matching_event(event_terms, tag_terms, environment, since, sqlite))
    elif since is not None:
        # With no other event filters, last_seen also covers legacy sampled-out events.
        conditions.append(Issue.last_seen >= since)

    return and_(True, *conditions)


def _apply_negation(condition: ColumnElement[bool], term: Term) -> ColumnElement[bool]:
    return not_(func.coalesce(condition, False)) if term.negated else condition


def _event_conditions(
    model: type[IssueOccurrence] | type[Event],
    terms: list[Term],
    environment: list[str] | None,
    since: datetime | None,
) -> list[ColumnElement[bool]]:
    fields = {
        "level": model.level,
        "platform": model.platform,
        "release": model.release,
        "environment": model.environment,
    }
    conditions = [
        _apply_negation(match(fields[term.key or ""], term.value), term) for term in terms
    ]
    if environment:
        conditions.append(or_(*(match(model.environment, value) for value in environment)))
    if since is not None:
        conditions.append(model.timestamp >= since)
    return conditions


def _matching_event(
    event_terms: list[Term],
    tag_terms: list[Term],
    environment: list[str] | None,
    since: datetime | None,
    sqlite: bool,
) -> ColumnElement[bool]:
    occurrences = select(1).where(
        IssueOccurrence.issue_id == Issue.id,
        IssueOccurrence.project_id == Issue.project_id,
    )
    matching = occurrences.where(
        *_event_conditions(IssueOccurrence, event_terms, environment, since),
        *(_apply_negation(_tag_condition(term, sqlite), term) for term in tag_terms),
    ).exists()

    if not tag_terms:
        has_occurrence = exists().where(
            IssueOccurrence.project_id == Event.project_id,
            IssueOccurrence.event_id == Event.event_id,
        )
        legacy = exists().where(
            Event.issue_id == Issue.id,
            Event.project_id == Issue.project_id,
            *_event_conditions(Event, event_terms, environment, since),
            ~has_occurrence,
        )
        return or_(matching, and_(legacy_event_fallback_allowed(Issue.project_id), legacy))

    # Legacy payloads are compressed. An aggregate can only prove a single positive
    # tag predicate on its own, never co-occurrence or absence on an event.
    if len(tag_terms) == 1 and not (event_terms or environment or since or tag_terms[0].negated):
        term = tag_terms[0]
        legacy = exists().where(
            IssueTagValue.issue_id == Issue.id,
            IssueTagValue.key == (term.value if term.key == "has" else term.key),
        )
        if term.key != "has":
            legacy = legacy.where(match(IssueTagValue.value, term.value))
        return or_(
            matching,
            and_(legacy_event_fallback_allowed(Issue.project_id), ~occurrences.exists(), legacy),
        )
    return matching


def _tag_condition(term: Term, sqlite: bool) -> ColumnElement[bool]:
    has = term.key == "has"
    key = term.value if has else term.key or ""
    if sqlite:
        # json_each compares literal keys, including quotes and dots in SDK tags.
        tags = func.json_each(IssueOccurrence.tags).table_valued("key", "value")
        tag = exists().where(tags.c.key == key)
        return tag if has else tag.where(match(tags.c.value, term.value))

    tags_jsonb = type_coerce(IssueOccurrence.tags, JSONB)
    if has:
        return tags_jsonb.has_key(key)
    return match(tags_jsonb[key].astext, term.value)


def _assignee_condition(value: str, user_id: int) -> ColumnElement[bool]:
    team = exists().where(IssueTeamAssignment.issue_id == Issue.id).correlate(Issue)
    if value == "me":
        return Issue.assigned_to_user_id == user_id
    if value == "none":
        return and_(Issue.assigned_to_user_id.is_(None), ~team)
    for prefix in ("team:", "user:", ""):
        identifier = value.removeprefix(prefix)
        if value.startswith(prefix) and identifier.isascii() and identifier.isdecimal():
            if len(identifier) > 19 or not 0 < int(identifier) <= 2**63 - 1:
                break
            if prefix == "team:":
                return team.where(IssueTeamAssignment.team_id == int(identifier))
            return Issue.assigned_to_user_id == int(identifier)
    raise DomainError(400, "invalid_query", "Unknown assignee")
