from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import orjson
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from sqlalchemy import update
from test_autofix_settings import BODY, HISTORY, SETTINGS
from test_autofix_settings import resources as resources

from erivo.api.errors import DomainError, install_errors
from erivo.core.crypto import SecretBox
from erivo.domains.autofix.gateway import Gateway, capability
from erivo.domains.autofix.gateway_controller import MAX_REQUEST, router
from erivo.domains.autofix.gateway_schemas import Result
from erivo.domains.autofix.model_client import MAX_RESPONSE
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.queue import AutoFixQueue

MESSAGES = [{"role": "user", "content": "identify cause"}]
CHAT = "v1/chat/completions"


@pytest.fixture
async def live(resources, request):
    api, service, database, settings, _ = resources
    body = {
        **BODY,
        "mode": "draft_pr",
        **getattr(request, "param", {}),
    }
    assert (await api.put(SETTINGS, json=body)).status_code == 200
    assert (await api.post(HISTORY)).status_code == 200
    queue = AutoFixQueue(database)
    (run,) = await queue.claim()
    box = SecretBox(settings.SECRET_KEY)
    execution = str(uuid4())
    result = {
        "execution_id": execution,
        "base_sha": "a" * 40,
        "summary": "diagnosis",
        "changes": {"lib.py": "revision"},
        "verified": False,
    }
    state = {
        "execution_id": execution,
        "base_sha": result["base_sha"],
        "phase": "agent",
        "deadline": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
        "input": box.encrypt('{"files":{"lib.py":"original"}}'),
    }
    assert await queue.checkpoint(run, state)
    token = capability(settings, run.id, execution)
    transport = []

    def handler(request):
        transport.append(request)
        return replies.pop(0)

    replies = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as http:
        gateway = Gateway(queue, settings, service, box, http)

        class Dependencies(Provider):
            @provide(scope=Scope.APP)
            def internal(self) -> Gateway:
                return gateway

        app = FastAPI()
        install_errors(app)
        app.include_router(router)
        assert not app.openapi()["paths"]
        container = make_async_container(Dependencies())
        setup_dishka(container, app)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url=f"https://example.test/internal/autofix/{run.id}/{execution}/",
                headers={"Authorization": f"Bearer {token}"},
            ) as client:
                yield client, queue, run, state, result, transport, replies
        finally:
            await container.close()


async def test_capability_and_result(live, resources):
    client, queue, run, state, result, *_ = live
    _, _, _, settings, _ = resources
    response = await client.get("input")
    assert response.json() == {"files": {"lib.py": "original"}}
    assert response.headers["cache-control"] == "no-store"
    for token in [
        "",
        capability(settings, run.id + 1, state["execution_id"]),
        capability(settings, run.id, "wrong"),
    ]:
        assert (
            await client.get("input", headers={"Authorization": f"Bearer {token}"})
        ).status_code == 403
    for change in [
        {"execution_id": "other"},
        {"base_sha": "b" * 40},
        {"verified": True},
        {"summary": "bad\x00report"},
        {"extra": 1},
    ]:
        assert (await client.post("result", json={**result, **change})).status_code == 422
    assert (await client.post("result", json=result)).status_code == 204
    assert (await client.post("result", json=result)).status_code == 204
    assert (await client.post("result", json={**result, "summary": "other"})).status_code == 409
    assert (await client.get("input")).status_code == 403
    assert (await client.post(CHAT, json={"messages": MESSAGES})).status_code == 403
    saved = (await queue.current(run.id)).state["result"]["data"]
    assert saved.startswith("enc:") and "revision" not in saved
    assert (
        Result.model_validate_json(SecretBox(settings.SECRET_KEY).decrypt(saved)).model_dump()
        == result
    )
    settings.SECRET_KEY = "weak"
    with pytest.raises(DomainError):
        capability(settings, run.id, state["execution_id"])


async def test_check_phase_and_revocation(live, resources):
    client, queue, run, state, result, *_ = live
    api = resources[0]
    assert await queue.checkpoint(run, {**state, "phase": "checks"})
    assert (await client.post(CHAT, json={"messages": MESSAGES})).status_code == 403
    assert (await client.post("result", json=result)).status_code == 422
    payload = {**result, "verified": True, "changes": {}}
    assert (await client.post("result", json=payload)).status_code == 204
    assert (
        await api.put(SETTINGS, json={**BODY, "version": 1, "mode": "disabled"})
    ).status_code == 200
    assert (await client.post("result", json=payload)).status_code == 403


async def test_expiry(live, resources):
    client, queue, run, state, *_ = live
    database = resources[2]
    expired = datetime.now(UTC) - timedelta(minutes=1)
    assert await queue.checkpoint(run, {**state, "deadline": expired.isoformat()})
    assert (await client.get("input")).status_code == 403
    assert await queue.checkpoint(run, state)
    async with database.transaction() as session:
        await session.execute(
            update(AutoFixRun).where(AutoFixRun.id == run.id).values(due_at=expired)
        )
    assert (await client.get("input")).status_code == 403


@pytest.mark.parametrize(
    "live,endpoint",
    [
        ({"provider": "openai"}, "https://api.openai.com/v1/chat/completions"),
        ({"provider": "anthropic"}, "https://api.anthropic.com/v1/chat/completions"),
        ({"provider": "openrouter"}, "https://openrouter.ai/api/v1/chat/completions"),
    ],
    indirect=["live"],
)
async def test_provider_proxy(live, endpoint):
    client, queue, run, _, _, calls, replies = live
    for patch in [
        {"stream": True},
        {"tools": [{"type": "function", "function": {"name": "terminal"}}]},
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": "http://user.invalid"}],
                }
            ]
        },
    ]:
        assert (await client.post(CHAT, json={"messages": MESSAGES, **patch})).status_code == 422
    assert (await client.post(CHAT, content=b"x" * (MAX_REQUEST + 1))).status_code == 413
    assert not calls
    replies.append(httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]}))
    response = await client.post(
        CHAT, json={"messages": MESSAGES, "model": "other", "max_tokens": 200000, "custom": True}
    )
    assert response.status_code == 200
    assert calls[0].url == endpoint
    assert calls[0].headers["authorization"] == "Bearer provider-key"
    assert orjson.loads(calls[0].content) == {
        "messages": MESSAGES,
        "model": "model",
        "max_tokens": 4096,
    }
    for bad in [
        httpx.Response(302, headers={"location": "https://other.invalid"}),
        httpx.Response(400, text="provider-key"),
        httpx.Response(200, json={"choices": [{"message": {"content": "provider-key"}}]}),
        httpx.Response(200, content=b"x" * (MAX_RESPONSE + 1)),
    ]:
        replies.append(bad)
        response = await client.post(CHAT, json={"messages": MESSAGES})
        assert response.status_code == 502 and "provider-key" not in response.text
    assert len(calls) == 5
    execution = (await queue.current(run.id)).state["execution_id"]
    for _ in range(15):
        assert await queue.reserve_call(run.id, execution, 20)
    assert (await client.post(CHAT, json={"messages": MESSAGES})).status_code == 429


@pytest.mark.parametrize("live", [{"mode": "analyze", "verification": "static"}], indirect=True)
async def test_analysis_cannot_patch_or_submit_checks(live):
    client, queue, run, state, result, *_ = live
    tools = [{"type": "function", "function": {"name": "apply_patch"}}]
    response = await client.post(CHAT, json={"messages": MESSAGES, "tools": tools})
    assert response.status_code == 422
    assert (await client.post("result", json=result)).status_code == 422
    assert await queue.checkpoint(run, {**state, "phase": "checks"})
    assert (await client.get("input")).status_code == 403


@pytest.mark.parametrize("live", [{"mode": "suggest", "verification": "static"}], indirect=True)
async def test_suggestion_accepts_agent_edits_without_checks(live):
    client, queue, run, state, result, *_ = live
    assert (await client.post("result", json=result)).status_code == 204
    assert await queue.checkpoint(run, {**state, "phase": "checks"})
    assert (await client.get("input")).status_code == 403


@pytest.mark.parametrize(
    "live",
    [{"harness": "native", "mode": "suggest", "verification": "static", "profile": ""}],
    indirect=True,
)
async def test_gateway_denies_native_agent(live):
    client, *_, calls, _ = live
    assert (await client.get("input")).status_code == 403
    assert (await client.post(CHAT, json={"messages": MESSAGES})).status_code == 403
    assert not calls
