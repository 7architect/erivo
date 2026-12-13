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
