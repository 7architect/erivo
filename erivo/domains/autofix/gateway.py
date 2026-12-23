import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from erivo.api.errors import DomainError, forbidden
from erivo.core.crypto import ENCRYPTED_PREFIX, SecretBox
from erivo.core.settings import Settings
from erivo.domains.autofix import model_client
from erivo.domains.autofix.gateway_schemas import Completion, Result
from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.autofix.queue import AutoFixQueue
from erivo.domains.autofix.settings import AutoFixSettingsService, RuntimeConfig


def capability(settings: Settings, run_id: int, execution_id: str) -> str:
    if len(settings.SECRET_KEY.strip()) < 32:
        raise DomainError(503, "autofix_unavailable", "AutoFix requires a secure secret")
    message = f"erivo:autofix:v1:{run_id}:{execution_id}".encode()
    return hmac.digest(settings.SECRET_KEY.encode(), message, "sha256").hex()


@dataclass(frozen=True, slots=True)
class _Session:
    run: AutoFixRun
    config: RuntimeConfig
    execution_id: str
    deadline: datetime


def _bad_request() -> DomainError:
    return DomainError(422, "invalid_autofix_request", "Invalid request")


def _payload(request: Completion, config: RuntimeConfig) -> dict[str, Any]:
    allowed = {"search_code", "read_source", "compare_release"}
    if config.mode in ("suggest", "draft_pr"):
        allowed.add("apply_patch")
    if request.stream or any(
        str(tool.function.get("name")) not in allowed for tool in request.tools
    ):
        raise _bad_request()
    return request.model_dump(exclude_unset=True, exclude={"stream"})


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

    async def authorize(self, auth: str, run_id: int, execution_id: str) -> _Session:
        expected = f"Bearer {capability(self._settings, run_id, execution_id)}"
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
            or (run.state["phase"] == "agent" and config.harness != "hermes")
            or (
                run.state["phase"] == "checks"
                and (config.mode == "analyze" or config.verification != "runner")
            )
        ):
            raise forbidden()
        return _Session(run, config, execution_id, deadline)

    def input(self, session: _Session) -> bytes:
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
        return body

    async def submit(self, session: _Session, auth: str, result: Result) -> None:
        run = session.run
        if (
            result.execution_id != session.execution_id
            or result.base_sha != run.state.get("base_sha")
            or (result.verified and run.state["phase"] != "checks")
            or (
                result.changes
                and (run.state["phase"] != "agent" or session.config.mode == "analyze")
            )
            or datetime.now(UTC) >= session.deadline
        ):
            raise _bad_request()
        payload = {"data": self._secrets.encrypt(result.model_dump_json())}
        if not await self._queue.result(run.id, session.execution_id, payload):
            # Fernet uses a random IV. Compare the decoded results under fresh authorization.
            fresh = await self.authorize(auth, run.id, session.execution_id)
            try:
                stored = fresh.run.state["result"]["data"]
                previous = Result.model_validate_json(self._secrets.decrypt(stored))
            except (KeyError, TypeError, ValueError):
                raise forbidden() from None
            if previous != result:
                raise DomainError(409, "autofix_result_conflict", "Result already submitted")

    async def complete(self, session: _Session, request: Completion) -> dict[str, Any]:
        if session.run.state["phase"] != "agent" or "result" in session.run.state:
            raise forbidden()
        payload = _payload(request, session.config)
        remaining = (session.deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise forbidden()
        if not await self._queue.reserve_call(session.run.id, session.execution_id, 20):
            raise DomainError(429, "autofix_budget", "Execution unavailable or budget exhausted")
        try:
            return await model_client.complete(self._http, session.config, payload, remaining)
        except (TimeoutError, httpx.HTTPError, ValueError):
            raise DomainError(502, "autofix_provider", "Provider unavailable") from None
