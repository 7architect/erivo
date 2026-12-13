import asyncio
from pathlib import Path

import httpx
import pytest

from erivo.core.settings import Settings
from erivo.runners.api import create_app

ADMIN = {"email": "owner@example.test", "password": "for-testing-only"}
ORIGIN = "http://localhost:8000"


def test_key_lifecycle(tmp_path: Path):
    settings = Settings(LITE_DATA_DIR=tmp_path)
    assert settings.lite and settings.standalone and not settings.VALKEY_URL
    assert settings.SECRET_KEY != Settings().SECRET_KEY
    assert settings.SECRET_KEY == Settings(LITE_DATA_DIR=tmp_path).SECRET_KEY
    key = tmp_path / ".secret-key"
    assert key.stat().st_mode & 0o777 == 0o600
    key.unlink()
    (tmp_path / "erivo.db").write_bytes(b"existing")
    with pytest.raises(ValueError, match="restore"):
        Settings(LITE_DATA_DIR=tmp_path)
    assert Settings(LITE_DATA_DIR=tmp_path, SECRET_KEY="override").SECRET_KEY == "override"


def test_database_override(tmp_path: Path):
    for url in ("sqlite+aiosqlite:///:memory:", "postgresql+asyncpg://db/test"):
        settings = Settings(LITE_DATA_DIR=tmp_path, DATABASE_URL=url)
        assert not settings.standalone
        assert url == settings.DATABASE_URL
        assert not list(tmp_path.iterdir())


async def test_bootstrap_once(tmp_path: Path):
    for first in (True, False):
        app = create_app(Settings(LITE_DATA_DIR=tmp_path))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=ORIGIN + "/api/0/auth/",
                headers={"Origin": ORIGIN},
            ) as api,
        ):
            options = (await api.get("options/")).json()
            assert options["setup"] is first and not options["registration"]
            if first:
                cross_origin = await api.post(
                    "bootstrap/", json=ADMIN, headers={"Origin": "http://other"}
                )
                assert cross_origin.status_code == 403
                attempts = [dict(ADMIN, email=f"owner{i}@example.test") for i in range(2)]
                results = await asyncio.gather(
                    *(api.post("bootstrap/", json=user) for user in attempts)
                )
                assert sorted(r.status_code for r in results) == [204, 403]
                owner = attempts[next(i for i, r in enumerate(results) if r.status_code == 204)]
            assert (await api.post("bootstrap/", json=ADMIN)).status_code == 403
            assert (await api.post("register/", json=ADMIN)).status_code == 403
            login = (await api.post("login/", json=owner)).raise_for_status().json()
            me = await api.get("me/", headers={"Authorization": "Bearer " + login["token"]})
            assert me.json()["is_superuser"] is True
