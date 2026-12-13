import json
from pathlib import Path

import httpx
import pytest

from scripts.migrate_from_sentry import client, export_history, migrate, pages


def test_import_and_retry() -> None:
    created = []

    def source(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        if request.url.path.endswith("projects/"):
            if request.url.query:
                return httpx.Response(200, json=[{"slug": "INVALID", "name": "Backend"}])
            return httpx.Response(
                200,
                json=[{"slug": "web", "name": "Web", "platform": "javascript", "secret": "omit"}],
                headers={"link": '<?cursor=2>; rel="next"; results="true"'},
            )
        if request.url.path.endswith("releases/"):
            return httpx.Response(200, json=[{"version": "v1", "projects": [{"slug": "web"}]}])
        return httpx.Response(200, json={"name": "Test"})

    def destination(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            created.append(json.loads(request.content))
            return httpx.Response(201)
        if not created:
            return httpx.Response(404)
        if request.url.path.endswith("projects/"):
            return httpx.Response(200, json=[created[1]])
        return httpx.Response(200)

    with (
        httpx.Client(
            base_url="https://source.example/api/0/", transport=httpx.MockTransport(source)
        ) as src,
        httpx.Client(
            base_url="https://target.example/api/0/", transport=httpx.MockTransport(destination)
        ) as dst,
    ):
        plan = migrate(src, dst, "test", apply=False, releases=True)
        assert not created
        assert plan[2]["result"].startswith("skipped")
        migrate(src, dst, "test", apply=True, releases=True)
        migrate(src, dst, "test", apply=True, releases=True)
        assert len(created) == 3
        assert created[1] == {"slug": "web", "name": "Web", "platform": "javascript"}
        assert created[2]["projects"] == ["web"]


def test_migration_bounds() -> None:
    with pytest.raises(ValueError):
        client("http://nonlocal.example", "test")

    def redirected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=[], headers={"link": '<https://elsewhere.example/>; rel="next"'}
        )

    with (
        httpx.Client(
            base_url="https://source.example/api/0/", transport=httpx.MockTransport(redirected)
        ) as api,
        pytest.raises(ValueError, match="changed endpoint"),
    ):
        list(pages(api, "projects/"))


def test_private_archive(tmp_path: Path) -> None:
    path = tmp_path / "test.jsonl"

    def source(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"id": "16"}])

    with httpx.Client(
        base_url="https://source.example/api/0/", transport=httpx.MockTransport(source)
    ) as api:
        export_history(api, "test", path)
        with pytest.raises(FileExistsError):
            export_history(api, "test", path)
    assert path.stat().st_mode & 0o777 == 0o600
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 4 and rows[-1]["complete"]
