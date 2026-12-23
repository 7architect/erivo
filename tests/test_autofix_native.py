import httpx
import orjson
import pytest

from erivo.domains.autofix.native import propose
from erivo.domains.autofix.runtime import ExecutionError
from erivo.domains.autofix.settings import RuntimeConfig

TASK = {
    "execution_id": "job",
    "base_sha": "a" * 40,
    "context": {"exception_type": "TypeError"},
    "files": {"app.py": "return 1"},
    "release_files": {"app.py": "return 0"},
    "repo": "private/repo",
}
FIX = {"summary": "Check for missing data", "changes": {"app.py": "return 2"}}


def config(mode="suggest"):
    return RuntimeConfig(
        project_id=1,
        version=1,
        mode=mode,
        provider="compatible",
        model="local-model",
        profile="",
        installation_id=2,
        repository_id=3,
        repository="private/repo",
        branch="main",
        api_key="private-key",
        base_url="https://models.test/v1/",
        harness="native",
        verification="static",
    )


@pytest.fixture
def provider(monkeypatch):
    replies = []

    async def send(self, request):
        assert request.url == "https://models.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer private-key"
        body = orjson.loads(request.content)
        assert set(body) == {"model", "messages", "max_tokens"}
        assert body["model"] == "local-model"
        system, context = body["messages"]
        assert system["role"] == "system" and context["role"] == "user"
        assert orjson.loads(context["content"]) == {
            k: TASK[k] for k in ("context", "base_sha", "files", "release_files")
        }
        return httpx.Response(200, request=request, json={"choices": [{"message": replies.pop()}]})

    monkeypatch.setattr(httpx.AsyncClient, "_send_single_request", send)
    return replies


async def test_proposal_has_no_tools_and_cannot_self_verify(provider):
    provider.append({"content": orjson.dumps(FIX).decode()})
    result = await propose(config(), TASK)
    assert result.changes == FIX["changes"] and not result.verified
    assert result.base_sha == TASK["base_sha"] and result.execution_id == TASK["execution_id"]


@pytest.mark.parametrize(
    "message",
    [
        {"content": "not json"},
        {"content": orjson.dumps({**FIX, "verified": True}).decode()},
        {"content": orjson.dumps(FIX).decode(), "tool_calls": [{"name": "shell"}]},
    ],
)
async def test_invalid_proposal_fails_closed(provider, message):
    provider.append(message)
    with pytest.raises(ExecutionError, match="invalid_model_result"):
        await propose(config(), TASK)


async def test_analysis_rejects_changes_but_allows_insufficient_evidence(provider):
    provider.append({"content": orjson.dumps(FIX).decode()})
    with pytest.raises(ExecutionError, match="invalid_model_result"):
        await propose(config("analyze"), TASK)
    provider.append({"content": '{"summary":"Missing frame","changes":{}}'})
    result = await propose(config("analyze"), TASK)
    assert not result.changes and result.summary == "Missing frame"


@pytest.mark.parametrize("status,retryable", [(503, True), (429, True), (401, False)])
async def test_provider_errors_are_redacted(monkeypatch, status, retryable):
    async def send(self, request):
        return httpx.Response(status, request=request, text="private-key")

    monkeypatch.setattr(httpx.AsyncClient, "_send_single_request", send)
    with pytest.raises(ExecutionError) as error:
        await propose(config(), TASK)
    assert error.value.reason == "autofix_provider"
    assert error.value.retryable is retryable
