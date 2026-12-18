from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from test_sdk_batches import entry
from test_sdk_batches import lite as lite

from erivo.core.settings import Settings
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.models import Project
from erivo.domains.releases.repository import ReleaseRepository
from erivo.domains.releases.service import ReleaseService
from erivo.domains.telemetry.models import Session, SessionAggregate

STARTED = "2026-01-01T10:20:00Z"
RELEASE = "app@1"


def aggregates(*groups, **kwargs):
    return entry("sessions", {"attrs": {"release": RELEASE}, "aggregates": groups}, **kwargs)


async def test_aggregate_delivery_is_acked_and_counted_only_once(lite):
    database, buffer, pipeline = lite
    item = aggregates(
        {"started": STARTED, "exited": 2, "errored": 3, "did": "private-user"},
        {"started": "2026-01-01T11:20:00+01:00", "abnormal": 4, "crashed": 5},
        {"started": "2026-01-01T10:21:00Z", "unhandled": 6},
        {"started": STARTED, "crashed": True},
    )
    await buffer.put([item])
    [delivery] = await buffer.take(10, 100)
    await pipeline.process([delivery, delivery])
    status = await buffer.stats()
    assert (status["length"], status["pending"], status["dead"]) == (0, 0, 0)
    await pipeline.persist_batch(
        [replace(delivery, stream_id="100-0", original_id=delivery.stream_id)]
    )

    async with database.session() as db:
        assert not list(await db.scalars(select(Session)))
        first, second = await db.scalars(
            select(SessionAggregate).order_by(SessionAggregate.started_at)
        )
        assert first.started_at.replace(tzinfo=UTC) == datetime(2026, 1, 1, 10, 20, tzinfo=UTC)
        assert (first.exited, first.errored, first.abnormal, first.crashed) == (2, 3, 4, 5)
        assert (second.exited, second.unhandled) == (0, 6)
        assert await ReleaseRepository(db).aggregate_session_counts(1, RELEASE) == (20, 5)


@pytest.mark.parametrize("count", [-1, 2**32, 1.5, "4", True, None])
async def test_invalid_aggregate_counter_is_not_coerced(lite, count):
    _, _, pipeline = lite
    with pytest.raises(ValueError, match="No valid session aggregate groups"):
        await pipeline.persist_batch([aggregates({"started": STARTED, "exited": count})])


async def test_release_health_keeps_aggregate_counts_separate(lite, tmp_path):
    database, _, pipeline = lite
    async with database.transaction() as db:
        repo = ReleaseRepository(db)
        release = await repo.create(1, RELEASE, None, None)
        await repo.set_projects(release.id, 1, ["one", "two"])
        await db.execute(
            update(Project).where(Project.id == 1).values(settings={"scrub": {"email": True}})
        )
    data = {
        "attrs": {"release": RELEASE, "environment": "user@example.com", "ip_address": "192.0.2.1"},
        "aggregates": [{"started": STARTED, "exited": 80, "crashed": 20, "did": "private-user"}],
    }
    await pipeline.persist_batch(
        [
            entry("sessions", data),
            aggregates({"started": STARTED, "crashed": 8}, project_id=2, delivery="2-0"),
            entry(
                "session",
                {"sid": "real", "status": "crashed", "attrs": {"release": RELEASE}},
                "3-0",
            ),
        ]
    )
    async with database.session() as db:
        bucket = await db.scalar(select(SessionAggregate).where(SessionAggregate.project_id == 1))
        assert bucket.environment == "[Filtered]"

    service = ReleaseService(database, LocalStorage(str(tmp_path)))
    user = AuthenticatedUser(1, "admin@example.com", True, 1, ["*"])
    _, _, health = await service.get_detail(user, "example", RELEASE, "one")
    assert health is not None
    assert health.model_dump(by_alias=True) == {
        "sessions": 1,
        "users": 0,
        "errors": 0,
        "aggregateSessions": 100,
        "aggregateCrashed": 20,
        "crashFreeSessions": 0.0,
        "crashFreeUsers": None,
    }
    _, _, health = await service.get_detail(user, "example", RELEASE, "two")
    assert health is not None
    assert (health.aggregate_sessions, health.aggregate_crashed) == (8, 8)
    assert health.sessions == 0 and health.crash_free_sessions is None


async def test_aggregate_retention_uses_project_and_received_at(lite, tmp_path):
    database, _, pipeline = lite
    async with database.transaction() as db:
        await db.execute(update(Project).where(Project.id == 1).values(retention_days=1))
        await db.execute(update(Project).where(Project.id == 2).values(retention_days=7))
    received = datetime.now(UTC) - timedelta(days=2)
    started = {"started": STARTED, "exited": 1}
    await pipeline.persist_batch(
        [
            replace(aggregates(started), received_ms=int(received.timestamp() * 1000)),
            replace(
                aggregates(started, project_id=2, delivery="2-0"),
                received_ms=int(received.timestamp() * 1000),
            ),
        ]
    )
    await PartitionManager(database, Settings(LITE_DATA_DIR=tmp_path)).cleanup()
    async with database.session() as db:
        assert list(await db.scalars(select(SessionAggregate.project_id))) == [2]
