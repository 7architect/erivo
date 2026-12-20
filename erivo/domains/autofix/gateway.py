import asyncio
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

import httpx
import orjson
from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from erivo.api.errors import DomainError, forbidden
from erivo.core.crypto import ENCRYPTED_PREFIX, SecretBox
from erivo.core.settings import Settings
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.queue import AutoFixQueue
from erivo.domains.autofix.settings import AutoFixSettingsService, RuntimeConfig

router = APIRouter(prefix="/internal/autofix", route_class=DishkaRoute, include_in_schema=False)
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/chat/completions",
}
MAX_REQUEST = 2 * 1024 * 1024
MAX_RESPONSE = 512 * 1024


def capability(settings: Settings, run_id: int, execution_id: str) -> str:
    if len(settings.SECRET_KEY.strip()) < 32:
        raise DomainError(503, "autofix_unavailable", "AutoFix requires a secure secret")
    message = f"erivo:autofix:v1:{run_id}:{execution_id}".encode()
    return hmac.digest(settings.SECRET_KEY.encode(), message, "sha256").hex()


class Result(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    execution_id: str
    base_sha: str = Field(pattern="^[0-9a-f]{40}$")
    summary: str = Field(max_length=2000)
    changes: dict[str, str] = Field(max_length=5)
    verified: bool


@dataclass(frozen=True, slots=True)
class _Session:
    run: AutoFixRun
    config: RuntimeConfig
    execution_id: str
    deadline: datetime


def _bad_request() -> DomainError:
    return DomainError(422, "invalid_autofix_request", "Invalid request")


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_REQUEST:
            raise DomainError(413, "autofix_too_large", "Request too large")
        data.extend(chunk)
    return bytes(data)


def _response(body: bytes) -> Response:
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


class _Text(BaseModel):
    type: Literal["text"]
    text: str


class _Message(BaseModel):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    content: str | list[_Text] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class _Tool(BaseModel):
    type: Literal["function"]
    function: dict[str, Any]


class _Completion(BaseModel):
    messages: list[_Message] = Field(min_length=1, max_length=200)
    tools: list[_Tool] = Field(default_factory=list[_Tool], max_length=4)
    stream: bool = Field(default=False, strict=True)


def _payload(raw: bytes, config: RuntimeConfig) -> dict[str, Any]:
    try:
        request = _Completion.model_validate_json(raw)
    except ValidationError:
        raise _bad_request() from None
    allowed = {"search_code", "read_source", "compare_release"}
    if config.mode == "draft_pr":
        allowed.add("apply_patch")
    if request.stream or any(
        str(tool.function.get("name")) not in allowed for tool in request.tools
    ):
        raise _bad_request()
    payload = request.model_dump(exclude_unset=True, exclude={"stream"})
    return {**payload, "model": config.model, "max_tokens": 4096}


class Gateway:
    def __init__(
        self,
        queue: AutoFixQueue,
        settings: Settings,
        configs: AutoFixSettingsService,
        secrets: SecretBox,
        http: httpx.AsyncClient,
    ) -> None:
        self._queue = queue
        self._settings = settings
        self._configs = configs
        self._secrets = secrets
        self._http = http

    async def authorize(self, request: Request, run_id: int, execution_id: str) -> _Session:
        expected = f"Bearer {capability(self._settings, run_id, execution_id)}"
        auth = request.headers.get("authorization", "")
        if not hmac.compare_digest(expected.encode(), auth.encode()):
            raise forbidden()
        run = await self._queue.current(run_id)
        if (
            not run
            or run.status != "running"
            or run.due_at is None
            or run.state.get("execution_id") != execution_id
            or run.state.get("phase") not in ("agent", "checks")
        ):
            raise forbidden()
        try:
            deadline = datetime.fromisoformat(run.state["deadline"])
        except (TypeError, ValueError, KeyError):
            raise forbidden() from None
        due = run.due_at if run.due_at.tzinfo else run.due_at.replace(tzinfo=UTC)
        if deadline.tzinfo is None or min(deadline, due) <= datetime.now(UTC):
            raise forbidden()
        config = await self._configs.runtime(run.project_id)
        if (
            not config
            or config.version != run.config_version
            or (run.state["phase"] == "checks" and config.mode != "draft_pr")
        ):
            raise forbidden()
        return _Session(run, config, execution_id, deadline)

    def input(self, session: _Session) -> Response:
        state = session.run.state
        value = state.get("input")
        if (
            "result" in state
            or not isinstance(value, str)
            or not value.startswith(ENCRYPTED_PREFIX)
        ):
            raise forbidden()
        try:
            body = self._secrets.decrypt(value).encode()
        except ValueError:
            raise forbidden() from None
        return _response(body)

    async def submit(self, session: _Session, request: Request, raw: bytes) -> Response:
        try:
            result = Result.model_validate_json(raw)
        except ValidationError:
            raise _bad_request() from None
        run = session.run
        if (
            result.execution_id != session.execution_id
            or result.base_sha != run.state.get("base_sha")
            or (result.verified and run.state["phase"] != "checks")
            or (
                result.changes
                and (run.state["phase"] != "agent" or session.config.mode != "draft_pr")
            )
            or datetime.now(UTC) >= session.deadline
        ):
            raise _bad_request()
        payload = {"data": self._secrets.encrypt(result.model_dump_json())}
        if not await self._queue.result(run.id, session.execution_id, payload):
            # Fernet uses a random IV. Compare the decoded results under fresh authorization.
            fresh = await self.authorize(request, run.id, session.execution_id)
            try:
                stored = fresh.run.state["result"]["data"]
                previous = Result.model_validate_json(self._secrets.decrypt(stored))
            except (KeyError, TypeError, ValueError):
                raise forbidden() from None
            if previous != result:
                raise DomainError(409, "autofix_result_conflict", "Result already submitted")
        return Response(status_code=204)

    async def complete(self, session: _Session, raw: bytes) -> Response:
        if session.run.state["phase"] != "agent" or "result" in session.run.state:
            raise forbidden()
        payload = _payload(raw, session.config)
        remaining = (session.deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise forbidden()
        if not await self._queue.reserve_call(session.run.id, session.execution_id, 20):
            raise DomainError(429, "autofix_budget", "Execution unavailable or budget exhausted")
        try:
            async with asyncio.timeout(min(remaining, 90)):
                return await self._provider(session.config, payload)
        except (TimeoutError, httpx.HTTPError, ValueError):
            raise DomainError(502, "autofix_provider", "Provider unavailable") from None

    async def _provider(self, config: RuntimeConfig, payload: dict[str, Any]) -> Response:
        headers = {"Authorization": f"Bearer {config.api_key}", "Accept-Encoding": "identity"}
        async with self._http.stream(
            "POST",
            ENDPOINTS[config.provider],
            headers=headers,
            json=payload,
            follow_redirects=False,
            timeout=90,
        ) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError
            result = bytearray()
            async for chunk in response.aiter_bytes():
                if len(result) + len(chunk) > MAX_RESPONSE:
                    raise ValueError
                result.extend(chunk)
        data: Any = orjson.loads(result)
        if not isinstance(data, dict) or "error" in data:
            raise ValueError
        if not cast("dict[str, Any]", data).get("choices"):
            raise ValueError
        if config.api_key.encode() in result:
            raise ValueError
        return _response(bytes(result))


@router.get("/{run_id}/{execution_id}/input")
async def autofix_input(
    request: Request, run_id: int, execution_id: str, gateway: FromDishka[Gateway]
) -> Response:
    session = await gateway.authorize(request, run_id, execution_id)
    return gateway.input(session)


@router.post("/{run_id}/{execution_id}/result")
async def autofix_result(
    request: Request, run_id: int, execution_id: str, gateway: FromDishka[Gateway]
) -> Response:
    session = await gateway.authorize(request, run_id, execution_id)
    return await gateway.submit(session, request, await _body(request))


@router.post("/{run_id}/{execution_id}/v1/chat/completions")
async def autofix_completion(
    request: Request, run_id: int, execution_id: str, gateway: FromDishka[Gateway]
) -> Response:
    session = await gateway.authorize(request, run_id, execution_id)
    return await gateway.complete(session, await _body(request))
