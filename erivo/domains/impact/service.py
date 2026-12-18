from datetime import UTC, datetime, timedelta

from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.impact.repository import TOP_LIMIT, ImpactFacts, ImpactRepository
from erivo.domains.impact.schemas import (
    ImpactOut,
    ImpactPoint,
    ImpactQuality,
    ImpactQuery,
    ImpactTag,
    ImpactValue,
    ImpactWindow,
)
from erivo.domains.issues.access import IssueAccess

PERIODS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "14d": timedelta(days=14),
    "30d": timedelta(days=30),
}


class ImpactService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def get(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        query: ImpactQuery,
        org: str | None = None,
    ) -> ImpactOut:
        end = query.end or datetime.now(UTC).replace(microsecond=0)
        duration = PERIODS[query.period]
        start = end - duration
        step = timedelta(hours=1) if query.period == "24h" else timedelta(days=1)

        async with self._database.session() as session:
            item = await IssueAccess(session).require(user, issue_id, org)
            repository = ImpactRepository(session)
            users_allowed = await repository.users_allowed(item.issue.project_id)
            windows: list[ImpactWindow] = []
            for left, right in ((start, end), (start - duration, start)):
                facts = await repository.facts(
                    item.issue,
                    left,
                    right,
                    int(step.total_seconds()),
                    query.environment,
                    users_allowed=users_allowed,
                )
                windows.append(_window(facts, left, right, step))
            similar = await repository.similar(item)

        current, previous = windows
        user_delta = None
        if (
            current.users is not None
            and previous.users is not None
            and not current.quality.users_partial
            and not previous.quality.users_partial
        ):
            user_delta = current.users - previous.users
        return ImpactOut(
            current=current,
            previous=previous,
            event_delta=current.events - previous.events,
            user_delta=user_delta,
            similar_issues=similar,
        )


def _window(facts: ImpactFacts, start: datetime, end: datetime, step: timedelta) -> ImpactWindow:
    def values(name: str) -> list[ImpactValue]:
        return [
            ImpactValue(value=value, events=count)
            for value, count in facts.breakdowns.get(name, ())
        ]

    top_tags = [
        ImpactTag(key=name.removeprefix("tag:"), value=value, events=count)
        for name, entries in facts.breakdowns.items()
        if name.startswith("tag:")
        for value, count in entries
    ]
    top_tags.sort(key=lambda tag: (-tag.events, tag.key, tag.value))
    return ImpactWindow(
        start=start,
        end=end,
        events=facts.events,
        users=facts.users if facts.identified or not facts.events else None,
        series=[
            ImpactPoint(start=start + index * step, events=facts.buckets.get(index, 0))
            for index in range((end - start) // step)
        ],
        releases=values("releases"),
        environments=values("environments"),
        browsers=values("browsers"),
        operating_systems=values("operating_systems"),
        top_tags=top_tags[:TOP_LIMIT],
        quality=ImpactQuality(
            stored_events=facts.stored,
            identified_events=facts.identified,
            payload_coverage=facts.stored / facts.events if facts.events else None,
            users_partial=facts.identified != facts.events,
        ),
    )
