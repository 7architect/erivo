from dataclasses import dataclass
from datetime import datetime
from typing import cast as typed

from sqlalchemy import (
    BigInteger,
    Integer,
    and_,
    case,
    cast,
    distinct,
    extract,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.events.models import Event
from erivo.domains.impact.schemas import SimilarIssue, SimilarReason
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.issues.repository import IssueWithProject
from erivo.domains.pipeline.scrub import FILTERED
from erivo.domains.projects.models import Project

# No arbitrary custom keys, user tags, transactions, URLs or server names.
CATEGORICAL_TAGS = ("device.class", "level", "platform", "region", "runtime.name")
TOP_LIMIT = 10


@dataclass(frozen=True, slots=True)
class ImpactFacts:
    events: int
    stored: int
    identified: int | None
    users: int | None
    buckets: dict[int, int]
    breakdowns: dict[str, list[tuple[str, int]]]


class ImpactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def users_allowed(self, project_id: int) -> bool:
        settings = await self._session.scalar(
            select(Project.settings).where(Project.id == project_id)
        )
        scrub = (settings or {}).get("scrub")
        # Event.user_key can be derived from an email or IP before scrubbing and lacks
        # provenance. Do not query it if a project's additional scrub rules are active.
        return not isinstance(scrub, dict) or not any(
            typed(dict[str, object], scrub).get(key) for key in ("email", "ip", "deny_keys")
        )

    async def facts(
        self,
        issue: Issue,
        start: datetime,
        end: datetime,
        step_seconds: int,
        environment: str | None,
        *,
        users_allowed: bool,
    ) -> ImpactFacts:
        occurrence = IssueOccurrence
        epoch_start = literal(int(start.timestamp()), type_=BigInteger)
        if self._session.get_bind().dialect.name == "sqlite":
            # SQLite rounds fractional seconds in strftime; truncate before converting.
            epoch = cast(func.strftime("%s", func.substr(occurrence.timestamp, 1, 19)), Integer)
            bucket = cast((epoch - epoch_start) / step_seconds, Integer)
        else:
            epoch = extract("epoch", occurrence.timestamp)
            bucket = cast(func.floor((epoch - epoch_start) / step_seconds), Integer)

        user_key = func.nullif(func.nullif(Event.user_key, ""), FILTERED)
        filtered = (
            select(
                bucket.label("bucket"),
                occurrence.release,
                occurrence.environment,
                occurrence.tags,
                Event.event_id.label("stored_id"),
                (user_key if users_allowed else literal(None, type_=Event.user_key.type)).label(
                    "user_key"
                ),
            )
            .select_from(occurrence)
            .outerjoin(
                Event,
                and_(
                    Event.project_id == occurrence.project_id,
                    Event.issue_id == occurrence.issue_id,
                    Event.event_id == occurrence.event_id,
                    Event.received_at == occurrence.received_at,
                ),
            )
            .where(
                occurrence.project_id == issue.project_id,
                occurrence.issue_id == issue.id,
                occurrence.timestamp >= start,
                occurrence.timestamp < end,
            )
        )
        if environment is not None:
            filtered = filtered.where(occurrence.environment == environment)
        source = filtered.cte("impact_facts")
        facts = source.c

        # Keep coverage, bucket counts and rankings in the same SQL snapshot. The
        # response size stays bounded even for high-cardinality release and tag values.
        frequency = func.count().label("events")
        empty_number = literal(None, type_=Integer)
        summary = select(
            literal("summary").label("kind"),
            literal("").label("value"),
            empty_number.label("bucket"),
            frequency,
            func.count(facts.stored_id).label("stored"),
            func.count(facts.user_key).label("identified"),
            func.count(distinct(facts.user_key)).label("users"),
        ).select_from(source)
        series = select(
            literal("series"),
            literal(""),
            facts.bucket,
            frequency,
            empty_number,
            empty_number,
            empty_number,
        ).group_by(facts.bucket)
        tags = facts.tags
        dimensions = {
            "releases": facts.release,
            "environments": facts.environment,
            "browsers": func.coalesce(
                func.nullif(tags["browser"].as_string(), ""), tags["browser.name"].as_string()
            ),
            "operating_systems": func.coalesce(
                func.nullif(tags["os"].as_string(), ""), tags["os.name"].as_string()
            ),
            **{f"tag:{key}": tags[key].as_string() for key in CATEGORICAL_TAGS},
        }
        ranked_values = {
            name: (
                select(value.label("value"), frequency)
                .where(value.not_in(("", FILTERED)))
                .group_by(value)
                .order_by(frequency.desc(), value)
                .limit(TOP_LIMIT)
                .subquery()
            )
            for name, value in dimensions.items()
        }
        rankings = [
            select(
                literal(name),
                top.c.value,
                empty_number,
                top.c.events,
                empty_number,
                empty_number,
                empty_number,
            )
            for name, top in ranked_values.items()
        ]
        rows = await self._session.execute(
            union_all(summary, series, *rankings).order_by("kind", frequency.desc(), "value")
        )
        counts = (0, 0, None, None)
        buckets: dict[int, int] = {}
        breakdowns: dict[str, list[tuple[str, int]]] = {}
        for kind, value, index, events, stored, identified, users in rows:
            if kind == "summary":
                counts = (
                    events,
                    stored,
                    identified if users_allowed else None,
                    users if users_allowed else None,
                )
            elif kind == "series":
                buckets[index] = events
            else:
                breakdowns.setdefault(kind, []).append((value, events))
        return ImpactFacts(*counts, buckets, breakdowns)

    async def similar(self, item: IssueWithProject) -> list[SimilarIssue]:
        issue = item.issue
        same_title = Issue.title == issue.title if issue.title else literal(False)
        exception = issue.meta.get("type")
        same_location = (
            and_(Issue.culprit == issue.culprit, Issue.meta["type"].as_string() == exception)
            if issue.culprit and isinstance(exception, str) and exception
            else literal(False)
        )
        reason = case((same_location, "same_culprit_and_exception"), else_="same_title")
        statement = (
            select(Issue.id, Issue.short_id, reason)
            .where(
                Issue.project_id == issue.project_id,
                Issue.id != issue.id,
                Issue.type == issue.type,
                Issue.platform == issue.platform,
                or_(same_location, same_title),
            )
            .order_by(reason, Issue.last_seen.desc(), Issue.id.desc())
            .limit(TOP_LIMIT)
        )
        return [
            SimilarIssue(
                id=str(issue_id),
                short_id=f"{item.project_slug.upper()}-{short_id}",
                reason=typed(SimilarReason, reason),
            )
            for issue_id, short_id, reason in await self._session.execute(statement)
        ]
