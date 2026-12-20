import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete

from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.autofix.cluster_repository import ClusterRepository
from erivo.domains.autofix.models import AutoFixCluster, AutoFixConfig
from erivo.domains.autofix.queue import AutoFixQueue
from erivo.domains.autofix.repository import AutoFixRepository, Signal
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Organization
from erivo.domains.projects.models import Project

BOX = SecretBox("test only")


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.integration)])
def url(request, tmp_path, monkeypatch):
    if request.param == "sqlite":
        yield f"sqlite+aiosqlite:///{tmp_path / 'clusters.db'}"
        return

    from alembic import command
    from alembic.config import Config
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", driver="asyncpg") as pg:
        db_url = pg.get_connection_url()
        monkeypatch.setenv("DATABASE_URL", db_url)
        config = Config("alembic.ini")
        command.upgrade(config, "head")
        yield db_url
        command.downgrade(config, "501a320cd42a")


@pytest.fixture
async def db(url):
    database = Database(Settings(DATABASE_URL=url))
    try:
        if url.startswith("sqlite"):
            await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Org", slug="org"))
            await session.flush()
            session.add_all(
                Project(id=i, organization_id=1, name=str(i), slug=str(i)) for i in range(1, 4)
            )
            await session.flush()
            session.add_all(
                AutoFixConfig(project_id=i, mode="analyze", version=1, options={}) for i in (1, 2)
            )
            now = datetime.now(UTC)
            session.add_all(
                Issue(
                    id=i,
                    project_id=i,
                    short_id=1,
                    title="error",
                    level="error",
                    culprit="test",
                    platform="python",
                    type="error",
                    meta={},
                    first_seen=now,
                    last_seen=now,
                )
                for i in (1, 2)
            )
        yield database
    finally:
        await database.dispose()


def cluster(project_id=1):
    return AutoFixCluster(
        project_id=project_id,
        namespace=f"erivo-{project_id}",
        service_account="worker",
        encrypted_credentials=BOX.encrypt("cluster-secret"),
        smoke_id=uuid4().hex,
        status="checking",
        updated_at=datetime.now(UTC),
    )


async def test_replace_revokes_work_atomically_and_blocks_new_claims(db):
    queue = AutoFixQueue(db)
    async with db.transaction() as session:
        await AutoFixRepository(session).enqueue([Signal(1, 1, "new_issue", uuid4())])
    [old] = await queue.claim()
    assert await queue.checkpoint(old, {"execution_id": "old", "data": "private"})
    connection = cluster()
    with pytest.raises(RuntimeError, match="rollback"):
        async with db.transaction() as session:
            await ClusterRepository(session).replace(connection)
            raise RuntimeError("rollback")
    assert await queue.renew(old)
    async with db.transaction() as session:
        clusters = ClusterRepository(session)
        runs = AutoFixRepository(session)
        assert await clusters.get(1) is None
        assert (await runs.config(1)).version == 1
        await clusters.replace(connection)
        assert (await runs.config(1)).version == 2
        assert (await runs.config(2)).version == 1
        await runs.enqueue([Signal(p, p, "regression", uuid4()) for p in (1, 2)])
    cancelled = await queue.current(old.id)
    assert cancelled.status == "cancelled" and not cancelled.state
    assert not await queue.renew(old)
    [other] = await queue.claim(limit=1)
    assert other.project_id == 2
    assert not await queue.claim()
    async with db.transaction() as session:
        assert await ClusterRepository(session).transition(1, connection.smoke_id, "ready", None)
    [new] = await queue.claim()
    assert new.project_id == 1 and new.config_version == 2 and new.attempt == 1


async def test_replacement_and_concurrent_results_are_fenced(db):
    first = cluster()
    second = cluster()
    async with db.transaction() as session:
        repo = ClusterRepository(session)
        await repo.replace(first)
        previous = await repo.get(1)
        assert previous.smoke_id == first.smoke_id
        assert previous.encrypted_credentials not in repr(previous)
        assert "cluster-secret" not in repr(previous)
        await repo.replace(second)
        assert (await repo.get(1)).smoke_id == second.smoke_id
        assert (await AutoFixRepository(session).config(1)).version == 3
        assert not await repo.transition(1, first.smoke_id, "ready", None)
        assert not await repo.transition(2, second.smoke_id, "ready", None)

    async def submit(status):
        async with db.transaction() as session:
            return await ClusterRepository(session).transition(
                1, second.smoke_id, status, "smoke_failed" if status == "failed" else None
            )

    ready, failed = await asyncio.gather(submit("ready"), submit("failed"))
    assert ready != failed
    async with db.transaction() as session:
        repo = ClusterRepository(session)
        saved = await repo.get(1)
        assert saved.status == ("ready" if ready else "failed")
        assert saved.reason == (None if ready else "smoke_failed")
        assert BOX.decrypt(saved.encrypted_credentials) == "cluster-secret"
        assert not await repo.checking()
        await session.execute(delete(Project).where(Project.id == 1))
    async with db.session() as session:
        assert await ClusterRepository(session).get(1) is None


async def test_poll_rotation_preserves_check_started_at(db):
    oldest = datetime.now(UTC) - timedelta(minutes=1)
    async with db.transaction() as session:
        repo = ClusterRepository(session)
        for i in (1, 2, 3):
            connection = cluster(i)
            connection.updated_at = oldest + timedelta(seconds=3 - i)
            await repo.replace(connection)
        assert not await repo.checking(limit=0)
    for expected in (3, 2, 1, 3):
        async with db.transaction() as session:
            [row] = await ClusterRepository(session).checking(limit=1)
            assert row.project_id == expected
            assert row.updated_at.replace(tzinfo=UTC) == oldest + timedelta(seconds=3 - expected)
            assert row.last_polled_at is not None


async def test_reject_plaintext_bad_id_and_invalid_transition(db):
    async with db.transaction() as session:
        repo = ClusterRepository(session)
        plaintext = cluster()
        plaintext.encrypted_credentials = "awful-secret"
        with pytest.raises(ValueError, match="encrypted") as error:
            await repo.replace(plaintext)
        assert "awful-secret" not in str(error.value)
        invalid = cluster()
        invalid.smoke_id = "invalid"
        with pytest.raises(ValueError):
            await repo.replace(invalid)
        with pytest.raises(ValueError):
            await repo.transition(1, uuid4().hex, "checking", None)
        assert await repo.get(1) is None
        assert (await AutoFixRepository(session).config(1)).version == 1
