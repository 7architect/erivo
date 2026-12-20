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
from test_autofix_settings import BODY, HISTORY, SETTINGS
from test_autofix_settings import resources as resources

from erivo.api.errors import install_errors
from erivo.core.crypto import SecretBox
from erivo.domains.autofix.gateway import Gateway, router
from erivo.domains.autofix.github import GitHubApp, Snapshot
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


@pytest.mark.parametrize("scenario", ["ok", "analyze", "restart", "failed", "missing"])
async def test_full_service(resources, scenario):
    api, configs, db, settings, _ = resources
    mode = "analyze" if scenario == "analyze" else "draft_pr"
    assert (await api.put(SETTINGS, json={**BODY, "mode": mode})).status_code == 200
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
    run_id = (await api.post(HISTORY)).json()["id"]
    queue = AutoFixQueue(db)
    box = SecretBox(settings.SECRET_KEY)
    github = create_autospec(GitHubApp, instance=True)
    github.snapshot.return_value = Snapshot("org/project", "main", "a" * 40, "b" * 40, FILES, FILES)
    github.publish.return_value = "https://github.com/org/project/pull/3"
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
    finally:
        await container.close()
    run = await queue.current(run_id)
    assert run.state == {}
    assert jobs.started == (
        ["agent"] if scenario in ("missing", "analyze") else ["agent", "checks"]
    )
    assert len(jobs.cleaned) == len(jobs.started)
    assert run.status == ("failed" if scenario in ("failed", "missing") else "succeeded")
    if scenario in ("restart", "ok"):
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
    from erivo.tasks.autofix import runtime_config

    with pytest.raises(ValueError, match="SECRET_KEY"):
        runtime_config(Settings(SECRET_KEY="short"))
