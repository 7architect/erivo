from datetime import UTC, datetime
from uuid import uuid4

import orjson
import pytest
from sentry_sdk.session import Session as SDKSession
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.ingest.buffer import Entry
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.scrub import FILTERED, Scrubber
from erivo.domains.projects.models import Project
from erivo.domains.releases.repository import ReleaseRepository
from erivo.domains.telemetry.ingest import parse_telemetry
from erivo.domains.telemetry.models import Session
from erivo.domains.telemetry.repository import TelemetryRepository


@pytest.fixture
async def database(tmp_path):
    db = Database(Settings(LITE_DATA_DIR=tmp_path))
    try:
        await db.create_schema()
        async with db.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="One", slug="one"),
                    Project(id=2, organization_id=1, name="Two", slug="two"),
                ]
            )
        yield db
    finally:
        await db.dispose()


def session_update(data, *, project_id=1, received=1_767_225_600, scrubber=None):
    entry = Entry(project_id, "session", uuid4().hex, received * 1000, "", orjson.dumps(data))
    record = parse_telemetry(entry, scrubber or Scrubber())
    assert isinstance(record, Session)
    return record


@pytest.mark.parametrize("reversed_delivery", [False, True])
async def test_partial_session_updates_keep_start_and_outcome(database, reversed_delivery):
    sid = uuid4().hex
    start = session_update(
        {
            "sid": sid,
            "seq": 1,
            "status": "ok",
            "did": "user",
            "started": 1_767_225_000,
            "attrs": {"release": "app@1", "environment": "prod", "user_agent": "initial"},
        },
        received=1_767_225_602 if reversed_delivery else 1_767_225_600,
    )
    end = session_update(
        {
            "sid": sid,
            "seq": 2,
            "status": "crashed",
            "errors": 3,
            "duration": 0.25,
            "attrs": {"user_agent": "latest"},
        },
        received=1_767_225_601,
    )
    async with database.transaction() as session:
        await TelemetryRepository(session).save([end, start] if reversed_delivery else [start, end])
    async with database.transaction() as session:
        await TelemetryRepository(session).save(
            [
                session_update(
                    {
                        "sid": sid,
                        "seq": 0,
                        "status": "ok",
                        "errors": 99,
                        "duration": 90,
                        "started": 1_767_224_000,
                        "did": "stale",
                        "attrs": {"release": "old", "environment": "old", "user_agent": "stale"},
                    }
                )
            ]
        )
        stored = await session.get(Session, (1, sid))
        assert stored is not None
        assert stored.started_at.replace(tzinfo=UTC) == datetime.fromtimestamp(1_767_225_000, UTC)
        assert stored.received_at.replace(tzinfo=UTC) == end.received_at
        assert (stored.status, stored.errors, stored.duration_ms) == ("crashed", 3, 250)
        assert (stored.release, stored.did, stored.environment) == ("app@1", "user", "prod")
        assert stored.attributes == {
            "release": "app@1",
            "environment": "prod",
            "user_agent": "latest",
        }
        assert (stored.payload["seq"], stored.payload["started"]) == (2, 1_767_225_000)
        assert await ReleaseRepository(session).session_counts(1, "app@1") == (1, 1, 1, 1, 3)


async def test_session_start_requires_valid_timestamp_and_metadata_is_project_scoped(database):
    sid = uuid4().hex
    async with database.transaction() as session:
        await TelemetryRepository(session).save(
            [
                session_update({"sid": sid, "seq": 3, "status": "exited", "started": "bad"}),
                session_update(
                    {
                        "sid": sid,
                        "seq": 1,
                        "status": "ok",
                        "started": "2026-01-01T00:00:00Z",
                        "did": "other",
                        "attrs": {"release": "app@1", "environment": "prod"},
                    },
                    project_id=2,
                ),
                session_update(
                    {"sid": sid, "seq": 2, "status": "ok", "started": "also bad"},
                    received=1_767_225_605,
                ),
            ]
        )
    async with database.transaction() as session:
        local, foreign = await session.scalars(select(Session).order_by(Session.project_id))
        assert local.started_at.replace(tzinfo=UTC) == local.received_at.replace(tzinfo=UTC)
        assert (local.did, local.release, local.environment, local.attributes) == (
            None,
            None,
            None,
            {},
        )
        assert (foreign.status, foreign.did, foreign.release) == ("ok", "other", "app@1")
        assert await ReleaseRepository(session).session_counts(1, "app@1") == (0, 0, 0, 0, 0)
        assert await ReleaseRepository(session).session_counts(2, "app@1") == (1, 0, 1, 0, 0)
        # A later arrival can still supply the missing start without reopening the session.
        await TelemetryRepository(session).save(
            [session_update({"sid": sid, "seq": 4, "status": "ok", "started": 1_767_225_000})]
        )
        assert local.started_at.replace(tzinfo=UTC) == datetime.fromtimestamp(1_767_225_000, UTC)
        assert (local.status, local.payload["seq"]) == ("exited", 3)


async def test_filtered_session_users_are_unknown(database):
    scrubber = Scrubber({"email": True})
    rows = [
        session_update(
            SDKSession(did=did, release="app@1", status=status).to_json(), scrubber=scrubber
        )
        for did, status in [
            ("a@example.org", "crashed"),
            ("b@example.org", "exited"),
            ("known", "exited"),
        ]
    ]
    assert [row.did for row in rows] == [FILTERED, FILTERED, "known"]
    async with database.transaction() as session:
        await TelemetryRepository(session).save(rows)
    async with database.session() as session:
        assert await ReleaseRepository(session).session_counts(1, "app@1") == (3, 1, 1, 0, 0)
