import sys
from unittest.mock import AsyncMock

import pytest

from erivo.runners import main as cli


@pytest.mark.parametrize(
    ("raw_scopes", "expected"),
    [
        ("event:read, *", None),
        ("*,*", None),
        ("*", ["*"]),
        ("scim:write:1, event:read", ["scim:write:1", "event:read"]),
    ],
)
def test_create_token_scopes(monkeypatch, capsys, raw_scopes, expected):
    email = "owner@example.com"
    monkeypatch.setattr(
        sys, "argv", ["erivo", "create-token", "--email", email, "--scopes", raw_scopes]
    )
    settings = object()
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    monkeypatch.setattr(cli, "configure_logging", lambda: None)
    create = AsyncMock()
    monkeypatch.setattr(cli, "create_token", create)

    if expected is None:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
        assert "'*' must be the only scope" in capsys.readouterr().err
        create.assert_not_called()
    else:
        cli.main()
        create.assert_awaited_once_with(settings, email, "mcp", expected)
