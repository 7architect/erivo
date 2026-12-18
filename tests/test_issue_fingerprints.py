import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from test_merge_recurrence import event
from test_merge_recurrence import resources as resources

from erivo.api.errors import DomainError
from erivo.domains.events.models import Event, EventReceipt
from erivo.domains.fingerprints.models import FingerprintOccurrence
from erivo.domains.fingerprints.schemas import UnmergeIn
from erivo.domains.fingerprints.service import FingerprintsService
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.models import (
    Issue,
    IssueComment,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
)

MANAGER = AuthenticatedUser(1, "user1@example.com", False, 1, ["event:write"])
MEMBER = AuthenticatedUser(2, "user2@example.com", False, 1, ["event:read"])
ORG = "org-1"


async def merged_pair(resources):
    database, _, pipeline, issues = resources
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    a = event(1, "a", "one", base)
    b = event(1, "b", "two", base + timedelta(seconds=1))
    sampled_b = event(1, "b", "three", base + timedelta(seconds=2))
    await pipeline.persist_batch([a, b, sampled_b])
    async with database.session() as session:
        a_id, b_id = list(await session.scalars(select(Issue.id).order_by(Issue.title)))
    await issues.add_comment(MANAGER, b_id, "Keep triage history", ORG)
    await issues.merge(MANAGER, ORG, a_id, [b_id])
    return a_id, b_id, a, b, sampled_b, base


async def selection(service, issue_id, event_id):
    listing = await service.list_fingerprints(MANAGER, ORG, issue_id)
    assert listing.unavailable_reason is None
    picked = next(row for row in listing.fingerprints if row.latest_event_id == event_id)
    assert picked.strategies == ["sdk"]
    assert picked.revision is not None
    return UnmergeIn(fingerprint=picked.fingerprint, revision=picked.revision)


async def test_split_moves_samples_and_counts_once_and_routes_remerge(resources):
    database, _, pipeline, issues = resources
    source, retired, a, b, sampled_b, base = await merged_pair(resources)
    service = FingerprintsService(database)
    choice = await selection(service, source, b.event_id)
    result, repeat = await asyncio.gather(
        service.unmerge(MANAGER, ORG, source, choice),
        service.unmerge(MANAGER, ORG, source, choice),
    )
    assert result == repeat
    destination = int(result.issue_id)
    assert destination != retired
    async with database.session() as session:
        rows = list(await session.scalars(select(Issue).order_by(Issue.id)))
        assert [(row.id, row.times_seen, row.title) for row in rows] == [
            (source, 1, "a"),
            (destination, 2, "b"),
        ]
        assert [row.first_seen for row in rows] == [
            base.replace(tzinfo=None),
            (base + timedelta(seconds=1)).replace(tzinfo=None),
        ]
        assert set((await session.execute(select(Event.event_id, Event.issue_id))).all()) == {
            (UUID(a.event_id), source),
            (UUID(b.event_id), destination),
        }
        assert set(
            (
                await session.execute(select(IssueOccurrence.event_id, IssueOccurrence.issue_id))
            ).all()
        ) == {
            (UUID(a.event_id), source),
            (UUID(b.event_id), destination),
            (UUID(sampled_b.event_id), destination),
        }
        assert list(await session.scalars(select(IssueComment.issue_id))) == [source]
        assert set(
            (await session.execute(select(IssueStatBucket.issue_id, IssueStatBucket.count))).all()
        ) == {(source, 1), (destination, 2)}
        assert len(list(await session.scalars(select(EventReceipt.event_id)))) == 3
        assert set(
            (
                await session.execute(
                    select(IssueTagValue.issue_id, IssueTagValue.value, IssueTagValue.count).where(
                        IssueTagValue.key == "stage"
                    )
                )
            ).all()
        ) == {(source, "test", 1), (destination, "test", 2)}

    followup = event(1, "b", "four", base + timedelta(seconds=3))
    # The replay is sampled away; only the new delivery may change counts.
    await pipeline.persist_batch([sampled_b, followup])
    async with database.session() as session:
        assert (await session.get(Issue, destination)).times_seen == 3

    await issues.merge(MANAGER, ORG, source, [destination])
    with pytest.raises(DomainError, match="Refresh fingerprints"):
        await service.unmerge(MANAGER, ORG, source, choice)
    fresh = await selection(service, source, b.event_id)
    again = await service.unmerge(MANAGER, ORG, source, fresh)
    assert again != result
    async with database.session() as session:
        assert (await session.get(Issue, int(again.issue_id))).times_seen == 3


@pytest.mark.parametrize("remove_occurrence", [True, False])
async def test_missing_legacy_or_expired_provenance_never_guesses(resources, remove_occurrence):
    database, _, _, _ = resources
    source, _, _, b, sampled, _ = await merged_pair(resources)
    service = FingerprintsService(database)
    body = await selection(service, source, b.event_id)
    async with database.transaction() as session:
        model = IssueOccurrence if remove_occurrence else FingerprintOccurrence
        await session.execute(delete(model).where(model.event_id == UUID(sampled.event_id)))
    view = await service.list_fingerprints(MANAGER, ORG, source)
    assert view.unavailable_reason == "incomplete_history"
    assert sum(row.times_seen for row in view.fingerprints) == 2
    with pytest.raises(DomainError) as error:
        await service.unmerge(MANAGER, ORG, source, body)
    assert error.value.code == "incomplete_history"
    async with database.session() as session:
        assert [(row.id, row.times_seen) for row in await session.scalars(select(Issue))] == [
            (source, 3)
        ]


async def test_write_access_and_last_fingerprint(resources):
    database, _, _, _ = resources
    source, _, _, b, _, _ = await merged_pair(resources)
    service = FingerprintsService(database)
    body = await selection(service, source, b.event_id)
    assert (await service.list_fingerprints(MEMBER, ORG, source)).fingerprints
    with pytest.raises(DomainError) as denied:
        await service.unmerge(MEMBER, ORG, source, body)
    assert denied.value.status in {403, 404}
    with pytest.raises(DomainError) as wrong_org:
        await service.unmerge(MANAGER, "org-2", source, body)
    assert wrong_org.value.status in {403, 404}

    split = await service.unmerge(MANAGER, ORG, source, body)
    remaining = await service.list_fingerprints(MANAGER, ORG, source)
    assert remaining.unavailable_reason == "single_fingerprint"
    assert remaining.fingerprints[0].revision is not None
    with pytest.raises(DomainError) as last:
        await service.unmerge(
            MANAGER,
            ORG,
            source,
            UnmergeIn(
                fingerprint=remaining.fingerprints[0].fingerprint,
                revision=remaining.fingerprints[0].revision,
            ),
        )
    assert last.value.code == "single_fingerprint"
    assert (
        await service.list_fingerprints(MANAGER, ORG, int(split.issue_id))
    ).unavailable_reason == ("single_fingerprint")


async def test_ingest_racing_split_preserves_same_final_totals(resources):
    database, _, pipeline, _ = resources
    source, _, _, b, sampled, base = await merged_pair(resources)
    service = FingerprintsService(database)
    body = await selection(service, source, b.event_id)
    new = event(1, "b", "four", base + timedelta(seconds=3))
    result, _ = await asyncio.gather(
        service.unmerge(MANAGER, ORG, source, body),
        pipeline.persist_batch([sampled, new]),
    )
    destination = int(result.issue_id)
    async with database.session() as session:
        assert (await session.get(Issue, source)).times_seen == 1
        assert (await session.get(Issue, destination)).times_seen == 3
        assert (
            await session.scalar(
                select(IssueOccurrence.issue_id).where(
                    IssueOccurrence.event_id == UUID(new.event_id)
                )
            )
            == destination
        )


async def test_bucket_mismatch_rolls_back_route_and_destination(resources):
    database, _, _, _ = resources
    source, _, _, b, _, _ = await merged_pair(resources)
    service = FingerprintsService(database)
    body = await selection(service, source, b.event_id)
    async with database.transaction() as session:
        bucket = await session.scalar(select(IssueStatBucket))
        bucket.count += 1
    with pytest.raises(DomainError) as error:
        await service.unmerge(MANAGER, ORG, source, body)
    assert error.value.code == "incomplete_history"
    async with database.session() as session:
        assert list(await session.scalars(select(Issue.id))) == [source]
        assert set(await session.scalars(select(IssueOccurrence.issue_id))) == {source}
        assert set(await session.scalars(select(Event.issue_id))) == {source}
    async with database.transaction() as session:
        bucket = await session.scalar(select(IssueStatBucket))
        bucket.count -= 1
    assert (await service.unmerge(MANAGER, ORG, source, body)).issue_id != str(source)
