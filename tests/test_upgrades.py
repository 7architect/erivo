import os
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest
from sqlalchemy import inspect, select, text
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.models import EventReceipt, Issue, metadata
from erivo.runners.api import create_app

pytestmark = pytest.mark.integration
V010 = "c0e72652cd02ef67bef2019848915e9dfff8fd79"


@pytest.fixture(params=["lite", "pro"])
def urls(request, tmp_path):
    if request.param == "lite":
        yield f"sqlite+aiosqlite:///{tmp_path / 'old.db'}", ""
        return
    with (
        PostgresContainer("postgres:17-alpine", driver="asyncpg") as pg,
        RedisContainer("valkey/valkey:8-alpine") as valkey,
    ):
        yield (
            pg.get_connection_url(),
            f"redis://{valkey.get_container_host_ip()}:{valkey.get_exposed_port(6379)}/0",
        )


@pytest.fixture
def upgraded(urls, tmp_path):
    old = tmp_path / "v0.1.0"
    archive = tmp_path / "source.tar"
    subprocess.run(
        ["git", "archive", "-o", archive, V010, "erivo", "migrations", "alembic.ini"], check=True
    )
    with tarfile.open(archive) as source:
        source.extractall(old, filter="data")
    options = dict(
        DATABASE_URL=urls[0],
        VALKEY_URL=urls[1],
        SERVER_ROLE="api",
        FILE_STORAGE="local",
        FILE_STORAGE_PATH=str(tmp_path / "files"),
    )
    env = dict(os.environ, **options)
    fixture = Path(__file__).parent / "fixtures" / "seed_v010.py"
    subprocess.run([sys.executable, "-"], input=fixture.read_bytes(), cwd=old, env=env, check=True)
    for _ in range(2):
        subprocess.run([sys.executable, "-m", "erivo", "migrate"], env=env, check=True)
    return Settings(**options)


async def test_upgrade_v010_preserves_project_and_event(upgraded):
    db = Database(upgraded)
    try:
        async with db.engine.connect() as conn:
            tables = await conn.run_sync(lambda c: inspect(c).get_multi_columns())
            for table in metadata.tables.values():
                columns = tables[(None, table.name)]
                assert set(table.columns.keys()) <= {column["name"] for column in columns}
            if not upgraded.lite:
                assert (None, "procrastinate_jobs") in tables
            else:
                assert not (await conn.execute(text("PRAGMA foreign_key_check"))).all()
        async with db.session() as session:
            assert (await session.scalars(select(Issue.times_seen))).all() == [1]
            assert (await session.scalars(select(EventReceipt.event_id))).one().hex == "a" * 32
    finally:
        await db.dispose()

    app = create_app(upgraded)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/0/"
        ) as api,
    ):
        login = await api.post(
            "auth/login/", json={"email": "owner@example.org", "password": "upgrade-test"}
        )
        api.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["token"]
        project = "projects/demo/app/"
        assert (await api.get(project)).raise_for_status().json()["retention_days"] == 42
        event = project + "events/" + "a" * 32 + "/"
        assert (await api.get(event)).raise_for_status().json()["message"] == "legacy error"
        files = event + "attachments/"
        (attachment,) = (await api.get(files)).raise_for_status().json()
        data = await api.get(files + attachment["id"] + "/")
        assert data.raise_for_status().content == b"legacy"
