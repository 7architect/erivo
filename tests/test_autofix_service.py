"""Real queue, event, configuration and gateway. Only the jobs and GitHub are simulated."""

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import create_autospec
from uuid import uuid4

import httpx
import orjson
import pytest
import zstandard
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from sqlalchemy import update
from test_autofix_github import key as key
from test_autofix_settings import BODY, HISTORY, SETTINGS
from test_autofix_settings import resources as resources

from erivo.api.errors import install_errors
from erivo.core.crypto import SecretBox
from erivo.domains.autofix.gateway import Gateway
from erivo.domains.autofix.gateway_controller import router
from erivo.domains.autofix.github import GitHubApp, GitHubError, Snapshot
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.queue import AutoFixQueue
from erivo.domains.autofix.runtime import ExecutionRef, ExecutionStatus
from erivo.domains.autofix.service import AutoFixService
from erivo.domains.events.models import Event

FILES = {"pkg/f.py": "def f(): return 0\n"}
CHANGES = {
    "pkg/f.py": "def f(): return 1\n",
    "tests/test_erivo_regression.py": "from pkg.f import f\ndef test_f(): assert f()==1\n",
}


class Jobs:
    def __init__(self, client, scenario):
        self.client = client
        self.scenario = scenario
        self.started = []
        self.cleaned = []

    async def ensure(self, spec):
        self.started.append(spec.phase)
        path = f"/internal/autofix/{spec.run_id}/{spec.execution_id}"
        headers = {"Authorization": "Bearer " + spec.token.get_secret_value()}
        body = (await self.client.get(path + "/input", headers=headers)).json()
        assert body["files"] == FILES
        assert "private" not in str(body)
        assert "provider-key" not in str(body)
        if spec.phase == "checks":
            assert body["changes"] == CHANGES
        if self.scenario != "missing":
            result = {
                "execution_id": str(spec.execution_id),
                "base_sha": body["base_sha"],
                "summary": "report",
                "verified": spec.phase == "checks" and self.scenario != "failed",
                "changes": CHANGES if spec.phase == "agent" and self.scenario != "analyze" else {},
            }
            response = await self.client.post(path + "/result", json=result, headers=headers)
            assert response.status_code == 204
        return ExecutionRef(backend="test", target="here", external_id=str(spec.execution_id))

    async def inspect(self, ref):
        if self.scenario == "restart":
            self.scenario = "ok"
            raise asyncio.CancelledError
        return ExecutionStatus(state="succeeded")

    async def cleanup(self, ref):
        self.cleaned.append(ref.external_id)

    cancel = cleanup


async def add_event(db):
    now = datetime.now(UTC)
    event = {
        "message": "private",
        "stacktrace": {"frames": [{"filename": "/private/pkg/f.py", "lineno": 1, "in_app": True}]},
    }
    async with db.transaction() as session:
        session.add(
            Event(
                event_id=uuid4(),
                received_at=now,
                timestamp=now,
                project_id=42,
                issue_id=12,
                release="v1",
                level="error",
                platform="python",
                title="private",
                payload=zstandard.ZstdCompressor().compress(orjson.dumps(event)),
            )
        )


@pytest.mark.parametrize("scenario", ["ok", "analyze", "restart", "retry", "failed", "missing"])
async def test_full_service(resources, scenario):
    api, configs, db, settings, _ = resources
    mode = "analyze" if scenario == "analyze" else "draft_pr"
    assert (await api.put(SETTINGS, json={**BODY, "mode": mode})).status_code == 200
    await add_event(db)
    now = datetime.now(UTC)
    run_id = (await api.post(HISTORY)).json()["id"]
    queue = AutoFixQueue(db)
    box = SecretBox(settings.SECRET_KEY)
    github = create_autospec(GitHubApp, instance=True)
    github.snapshot.return_value = Snapshot("org/project", "main", "a" * 40, "b" * 40, FILES, FILES)
    github.publish.return_value = "https://github.com/org/project/pull/3"
    if scenario == "retry":
        github.publish.side_effect = [
            GitHubError("github_http_503", True),
            github.publish.return_value,
        ]
    service = AutoFixService(db, settings, configs, queue, box, github)

    class Dependencies(Provider):
        @provide(scope=Scope.APP)
        def gateway(self) -> Gateway:
            return Gateway(queue, settings, configs, box, api)

    app = FastAPI()
    install_errors(app)
    app.include_router(router)
    container = make_async_container(Dependencies())
    setup_dishka(container, app)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://local"
        ) as client:
            jobs = Jobs(client, scenario)
            if scenario == "restart":
                with pytest.raises(asyncio.CancelledError):
                    await service.process((await queue.claim())[0], jobs)
                async with db.transaction() as session:
                    await session.execute(
                        update(AutoFixRun).values(due_at=now - timedelta(seconds=1))
                    )
            await service.batch(lambda _: nullcontext(jobs))
            if scenario == "retry":
                pending = await queue.current(run_id)
                assert pending.status == "queued" and pending.state["phase"] == "publish"
                assert pending.state["input"].startswith("enc:") and "report" not in str(
                    pending.state
                )
                async with db.transaction() as session:
                    await session.execute(update(AutoFixRun).values(due_at=now))
                await service.batch(lambda _: pytest.fail("unexpected second runner"))
                assert [call.args[1:] for call in github.publish.await_args_list] == [
                    (github.snapshot.return_value, CHANGES, run_id, 12)
                ] * 2
    finally:
        await container.close()
    run = await queue.current(run_id)
    assert run.state["base_sha"] == "a" * 40 and "input" not in run.state
    assert jobs.started == (
        ["agent"] if scenario in ("missing", "analyze") else ["agent", "checks"]
    )
    assert len(jobs.cleaned) == len(jobs.started)
    assert run.status == ("failed" if scenario in ("failed", "missing") else "succeeded")
    if scenario == "retry":
        assert run.summary == "report" and run.state["check_status"] == "passed"
        assert run.pr_url == github.publish.return_value
    elif scenario in ("restart", "ok"):
        github.publish.assert_awaited_once()
        assert run.pr_url == github.publish.return_value
    else:
        github.publish.assert_not_awaited()


async def test_scheduler_uses_selected_backend_and_stops():
    from contextlib import asynccontextmanager

    from erivo.core.settings import Settings
    from erivo.tasks import autofix

    settings = Settings(
        SECRET_KEY="local-test" * 4,
        AUTOFIX_GITHUB_APP_ID=1,
        AUTOFIX_GITHUB_PRIVATE_KEY="placeholder",
        AUTOFIX_GATEWAY_URL="https://gateway.example.org/internal/autofix",
        AUTOFIX_PROFILES={
            "python-313": {
                "agent_image": "agent@sha256:" + "1" * 64,
                "checks_image": "checks@sha256:" + "2" * 64,
            }
        },
    )
    stop = asyncio.Event()
    backend = object()
    from types import SimpleNamespace

    @asynccontextmanager
    async def fake_backend(project, config):
        assert config.namespace == "erivo-autofix"
        assert config.gateway_url == settings.AUTOFIX_GATEWAY_URL
        assert project == 42
        yield backend

    service = create_autospec(AutoFixService, instance=True)

    async def batch(backend_for):
        async with backend_for(42) as current:
            assert current is backend
            stop.set()

    service.batch.side_effect = batch
    async with asyncio.timeout(2):
        await autofix.schedule_autofix(
            service, settings, stop, SimpleNamespace(backend=fake_backend)
        )
    service.batch.assert_awaited_once()


def test_scheduler_rejects_unsafe_default_secret():
    from erivo.core.settings import Settings
    from erivo.domains.autofix.settings import runtime_config

    with pytest.raises(ValueError, match="SECRET_KEY"):
        runtime_config(Settings(SECRET_KEY="short"))


@pytest.mark.parametrize("scenario", ["suggest", "stale", "retry", "revoked"])
async def test_lite_without_runner(resources, monkeypatch, scenario, key):
    import subprocess

    import test_autofix_github as gh
    from test_autofix_settings import MEMBER

    from erivo.domains.autofix import native
    from erivo.domains.autofix.repository import AutoFixRepository

    api, configs, db, settings, users = resources
    settings.AUTOFIX_PROFILES = {}
    settings.AUTOFIX_GATEWAY_URL = ""
    settings.AUTOFIX_GITHUB_BINDINGS = {42: (3, 4)}
    publication = scenario in ("retry", "revoked")
    body = {
        **BODY,
        "mode": "draft_pr" if publication else "suggest",
        "profile": "",
        "harness": "native",
        "verification": "static",
    }
    assert (await api.put(SETTINGS, json=body)).status_code == 200
    await add_event(db)
    run_id = (await api.post(HISTORY)).json()["id"]
    queue = AutoFixQueue(db)
    github = gh.GitHub(key)
    monkeypatch.setattr(gh, "REPO", "org/project")
    monkeypatch.setattr(gh, "FILE", "pkg/f.py")
    monkeypatch.setattr(gh, "BRANCH", f"erivo/fix-12-{run_id}")
    github.expected_paths = {gh.FILE}
    github.fail_first_pull = publication
    github.allow_write = publication

    calls = []

    async def complete(http, config, payload):
        assert (
            not calls
            and "tools" not in payload
            and "private" not in payload["messages"][1]["content"]
        )
        calls.append(payload)
        if scenario == "stale":
            github.base = gh.HEAD
        fix = {"summary": "Original report", "changes": {gh.FILE: "value = 2\n"}}
        return {"choices": [{"message": {"content": orjson.dumps(fix).decode()}}]}

    def forbidden(*args, **kwargs):
        pytest.fail("No runner or subprocess allowed")

    monkeypatch.setattr(native.model_client, "complete", complete)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    async with httpx.AsyncClient(transport=httpx.MockTransport(github.handle)) as http:
        app = GitHubApp(http, 1, key, settings.AUTOFIX_GITHUB_BINDINGS)
        service = AutoFixService(db, settings, configs, queue, SecretBox(settings.SECRET_KEY), app)
        await service.batch(forbidden)
        run = await queue.current(run_id)
        assert len(calls) == 1
        if publication:
            assert run.status == "queued" and run.reason == "github_http_503"
            assert run.state["phase"] == "publish" and "Original report" not in str(run.state)
            if scenario == "revoked":
                settings.AUTOFIX_GITHUB_BINDINGS.clear()
            async with db.transaction() as session:
                await session.execute(update(AutoFixRun).values(due_at=datetime.now(UTC)))
            await service.batch(forbidden)
            run = await queue.current(run_id)
            assert github.posts.count("/git/refs") == 1
            if scenario == "revoked":
                assert run.status == "cancelled" and not github.pulls
            else:
                assert run.summary == "Original report" and run.pr_url.endswith("/pull/9")
                assert len(github.pulls) == 1
            return
    assert not github.posts
    if scenario == "stale":
        assert run.reason == "github_base_changed" and "patch" not in run.state
        return
    assert run.state["patch"].startswith("enc:") and "value =" not in str(run.state)

    async def history():
        return (await api.get(HISTORY)).json()["items"][0]

    item = await history()
    assert "+value = 2" in item["patch"] and item["check_status"] == "not_run"
    assert item["base_sha"] == gh.BASE and item["harness"] == "native"
    manager = users[0]
    users[0] = MEMBER
    assert (await history())["patch"] is None
    users[0] = manager
    async with db.transaction() as session:
        await session.execute(
            update(AutoFixRun).values(finished_at=datetime.now(UTC) - timedelta(days=8))
        )
    assert (await history())["patch"] is None
    async with db.transaction() as session:
        await AutoFixRepository(session).expire_patches(datetime.now(UTC) - timedelta(days=7))
    assert "patch" not in (await queue.current(run.id)).state
