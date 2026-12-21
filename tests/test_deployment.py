import os
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from erivo.core.health import healthy
from erivo.core.settings import Settings


def test_background_readiness_requires_recent_heartbeat(tmp_path: Path) -> None:
    marker = tmp_path / "heartbeat"
    assert not healthy(marker)
    marker.touch()
    assert healthy(marker)
    stale = time.time() - 60
    os.utime(marker, (stale, stale))
    assert not healthy(marker)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("SECRET_KEY", "development-only-change-me"),
        ("PUBLIC_URL", "http://errors.example.org"),
        ("PUBLIC_URL", "https://errors.example.org/prefix"),
        ("DATABASE_URL", "postgresql+asyncpg://erivo:erivo@postgres/erivo"),
        ("DATABASE_URL", "sqlite+aiosqlite:///temp.db"),
        ("VALKEY_URL", ""),
        ("FRONTEND_ORIGINS", ["*"]),
        ("ALLOW_PRIVATE_WEBHOOKS", True),
    ],
)
def test_production_validation(field: str, value: object) -> None:
    config = Settings(
        PRODUCTION=True,
        SECRET_KEY="f" * 64,
        PUBLIC_URL="https://errors.example.org",
        DATABASE_URL="postgresql+asyncpg://erivo:generated@postgres/erivo",
    )
    with pytest.raises(ValidationError) as failure:
        Settings.model_validate({**config.model_dump(), field: value})
    assert config.SECRET_KEY not in str(failure.value)


async def test_ingest_metrics_expose_the_effective_queue_limit_only_to_operators(tmp_path):
    import httpx

    from erivo.domains.ingest.buffer import Entry, EventBuffer
    from erivo.runners.api import create_app

    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'monitor.db'}",
        VALKEY_URL="",
        SERVER_ROLE="api",
        METRICS_TOKEN="test-operator",
        INGEST_BUFFER_HIGH_WATERMARK=5,
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        assert (await api.get("/metrics")).status_code == 401
        buffer = await app.state.container.get(EventBuffer)
        await buffer.put([Entry(1, "event", "a" * 32, 1, "", b"{}")])
        response = await api.get("/metrics", headers={"Authorization": "Bearer test-operator"})
        assert response.status_code == 200
        assert "erivo_stream_length 1" in response.text.splitlines()
        assert "erivo_stream_high_watermark 5" in response.text.splitlines()
