from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from test_reliability import resources as resources
from test_reliability import urls as urls

from erivo.domains.events.models import Event
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueTagValue
from erivo.domains.issues.repository import IssueRepository
from erivo.domains.issues.search import IssueFilters, compile_terms, parse


@pytest.fixture
async def session(resources):
    database, _, settings = resources
    await PartitionManager(database, settings).maintain()
    async with database.transaction() as session:
        yield session


def issue(now):
    return Issue(
        id=1,
        project_id=1,
        short_id=1,
        title="Worker failed",
        culprit="jobs.run",
        level="error",
        platform="python",
        type="error",
        meta={},
        first_seen=now - timedelta(days=2),
        last_seen=now,
        last_release="v2_100%",
    )


def activity(now, *, environment, level, release, old=False):
    return {
        "issue_id": 1,
        "project_id": 1,
        "event_id": uuid4(),
        "timestamp": now - timedelta(days=2) if old else now,
        "received_at": now,
        "platform": "python",
        "environment": environment,
        "level": level,
        "release": release,
    }


async def search(session, query, **filters):
    result = await IssueRepository(session).search(1, 1, IssueFilters(query=query, **filters))
    return [item.issue.id for item in result.items]


async def test_filters_match_one_occurrence_even_without_sampled_event(session):
    now = datetime.now(UTC)
    session.add(issue(now))
    await session.flush()
    session.add_all(
        [
            IssueOccurrence(
                **activity(now, environment="prod", level="error", release="v2_100%"),
                tags={"region": "europe-west", "node": "blue", 'a."b': "literal"},
            ),
            IssueOccurrence(
                **activity(now, environment="dev", level="warning", release=None),
                tags={"region": "us-east", "node": "green"},
            ),
            IssueOccurrence(
                **activity(now, environment="prod", level="warning", release="v1", old=True),
                tags={"region": "us-east", "node": "green", "browser": "Chrome"},
            ),
        ]
    )

    prod = {"environment": ["staging", "prod"], "statsPeriod": "24h"}
    assert await search(session, 'is:unresolved assigned:none "worker failed"', **prod) == [1]
    assert not await search(session, "is:resolved", **prod)
    assert not await search(session, "level:error", project=["missing"], **prod)
    assert await search(
        session, r"level:err* release:v2_100%* region:EUROPE-* node:blue a.\"b:literal", **prod
    ) == [1]
    assert await search(session, "environment:prod level:warning release:v1 has:browser") == [1]
    assert not await search(session, "environment:prod level:warning release:v1", **prod)
    assert not await search(session, "environment:dev level:error release:v2*", **prod)
    assert not await search(session, "node:blue region:us-*")
    assert not await search(session, "region:us-* !node:green")
    assert await search(session, "!region:us-* !has:browser !release:v1", **prod) == [1]
    assert await search(session, "environment:dev !release:v* !missing:value") == [1]
    assert not await search(session, "release:v2X*")
    assert not await search(session, "has:browser", statsPeriod="24h")
    assert not await search(session, "browser:Chrome", statsPeriod="24h")
    assert await search(session, "browser:Chrome", statsPeriod="7d") == [1]
    assert await search(session, "platform:python !assigned:me jobs.*", project=["one"]) == [1]
    assert not await search(session, "!platform:python")


async def test_legacy_events_and_only_safe_tag_aggregate_fallback(session):
    now = datetime.now(UTC)
    session.add(issue(now))
    await session.flush()
    older = activity(now, environment="prod", level="warning", release="v1", old=True)
    recent = activity(now, environment="dev", level="error", release="v2")
    session.add_all(Event(**data, title="Worker failed", payload=b"") for data in (older, recent))
    session.add_all(
        IssueTagValue(issue_id=1, key=key, value=value, count=1, first_seen=now, last_seen=now)
        for key, value in (("region", "us-east"), ("node", "blue"))
    )

    assert await search(session, "level:warning release:v1", environment=["prod"]) == [1]
    assert not await search(session, "level:warning release:v1", statsPeriod="24h")
    assert not await search(session, "environment:prod level:error")
    assert await search(session, "region:us-east") == [1]
    assert not await search(session, "region:blue")
    assert not await search(session, "region:us")
    assert not await search(session, "region:eu-*")
    assert await search(session, "region:us-*") == [1]
    assert await search(session, "has:region") == [1]
    assert not await search(session, "has:reg")
    assert not await search(session, "has:browser")
    assert not await search(session, "!has:browser")
    assert not await search(session, "has:region", statsPeriod="24h")
    assert not await search(session, "region:us-east", environment=["prod"])
    assert not await search(session, "region:us-* node:blue")
    assert not await search(session, "region:us-* level:error")
    assert not await search(session, "region:us-*", statsPeriod="24h")
    assert not await search(session, "!region:other")

    # The occurrence is authoritative for its event ID. The other legacy Event still matches.
    session.add(IssueOccurrence(**(recent | {"environment": "staging"}), tags={"region": "eu"}))
    assert not await search(session, "environment:dev")
    assert await search(session, "environment:staging region:eu") == [1]
    assert await search(session, "environment:prod level:warning") == [1]
    assert not await search(session, "region:us-*")


def test_postgres_tag_predicates_use_same_occurrence_and_bound_values():
    statement = select(Issue.id).where(compile_terms(parse("has:node !node:test* region:eu"), 1))
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert sql.count("FROM issue_occurrences") == 1
    assert "issue_occurrences.tags ?" in sql
    assert "issue_occurrences.tags ->>" in sql
    assert "test%" in compiled.params.values()
    assert "eu" in compiled.params.values()
