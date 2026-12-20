"""AutoFix Job control through the namespace-scoped Kubernetes batch/v1 API."""

import asyncio
import ssl
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from erivo.adapters.autofix.identity import verify_service_account
from erivo.adapters.autofix.job import (
    EXECUTION_LABEL,
    OWNER_LABEL,
    RUNNER_ACCOUNT,
    SERVICE_ACCOUNT_DIR,
    SPEC_DIGEST,
    DNSLabel,
    build_job,
)
from erivo.adapters.autofix.job import ContainerProfile as ContainerProfile
from erivo.adapters.autofix.job import KubernetesConfig as KubernetesConfig
from erivo.domains.autofix.runtime import (
    ExecutionError,
    ExecutionRef,
    ExecutionSpec,
    ExecutionStatus,
)


class _Identity(BaseModel):
    namespace: DNSLabel
    name: str = Field(pattern="^erivo-af-[0-9a-f]{32}$")
    uid: str = Field(min_length=1, max_length=128)
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")


class _Metadata(BaseModel):
    name: str
    namespace: str
    uid: str
    labels: dict[str, str]
    annotations: dict[str, str]
    deletion_timestamp: str | None = Field(default=None, alias="deletionTimestamp")


class _Condition(BaseModel):
    type: str
    status: str
    reason: str = ""


class _Status(BaseModel):
    active: int = 0
    conditions: list[_Condition] = []


class _Job(BaseModel):
    metadata: _Metadata
    status: _Status = _Status()


def _status(job: _Job) -> ExecutionStatus:
    if job.metadata.deletion_timestamp:
        return ExecutionStatus(state="cancelled")
    for condition in job.status.conditions:
        if condition.status != "True":
            continue
        if condition.type == "Failed":
            deadline = condition.reason == "DeadlineExceeded"
            return ExecutionStatus(
                state="failed",
                reason="deadline_exceeded" if deadline else "job_failed",
                retryable=not deadline,
            )
        if condition.type == "Complete":
            return ExecutionStatus(state="succeeded")
    return ExecutionStatus(state="running" if job.status.active else "pending")


def _parse(response: httpx.Response, namespace: str, name: str, digest: str) -> _Job:
    try:
        job = _Job.model_validate_json(response.content)
    except ValidationError:
        raise ExecutionError("invalid_job") from None
    info = job.metadata
    if (
        info.namespace != namespace
        or info.name != name
        or not info.uid
        or info.labels.get(OWNER_LABEL) != RUNNER_ACCOUNT
        or info.labels.get(EXECUTION_LABEL) != name.removeprefix("erivo-af-")
        or info.annotations.get(SPEC_DIGEST) != digest
    ):
        raise ExecutionError("job_conflict")
    return job


class KubernetesBackend:
    def __init__(
        self,
        config: KubernetesConfig,
        client: httpx.AsyncClient,
        *,
        issue_token: Callable[[], Awaitable[str]] | None = None,
    ) -> None:
        self._issue_token = issue_token
        self._credential = ""
        self._refresh_at = 0.0
        self._config = config
        self._client = client
        self._jobs = f"{config.api_url}/apis/batch/v1/namespaces/{config.namespace}/jobs"

    async def _service_token(self) -> str:
        if self._issue_token is not None:
            # The issuer checks the namespace owner and authenticates the new
            # worker token before returning it. Renew before its 10 minute expiry.
            if time.monotonic() >= self._refresh_at:
                self._credential = await self._issue_token()
                self._refresh_at = time.monotonic() + 480
            return self._credential
        try:
            token = (await asyncio.to_thread(Path(self._config.token_file).read_text)).strip()
        except (OSError, UnicodeError):
            raise ExecutionError("kubernetes_credentials") from None
        if not token or token != self._credential:
            await verify_service_account(self._client, token, api_url=self._config.api_url)
            self._credential = token
        return token

    async def _request(
        self,
        method: Literal["POST", "GET", "DELETE"],
        name: str = "",
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        token = await self._service_token()
        try:
            response = await self._client.request(
                method,
                f"{self._jobs}/{name}" if name else self._jobs,
                json=body,
                headers={"Authorization": f"Bearer {token}"},
                timeout=10,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            raise ExecutionError("kubernetes_unavailable", retryable=True) from None
        code = response.status_code
        if response.is_success or code in (404, 409):
            return response
        if code in (408, 429) or code >= 500:
            raise ExecutionError("kubernetes_unavailable", retryable=True)
        if code in (401, 403):
            raise ExecutionError("kubernetes_denied")
        raise ExecutionError("kubernetes_rejected")

    async def ensure(self, spec: ExecutionSpec) -> ExecutionRef:
        body = build_job(self._config, spec)
        name = body["metadata"]["name"]
        digest = body["metadata"]["annotations"][SPEC_DIGEST]
        try:
            response = await self._request("POST", body=body)
        except ExecutionError as exc:
            if not exc.retryable:
                raise
            response = None
        if response is None or response.status_code == 409:
            response = await self._request("GET", name)
            if not response.is_success:
                raise ExecutionError("job_unconfirmed", retryable=True)
        elif not response.is_success:
            raise ExecutionError("namespace_unavailable")
        job = _parse(response, self._config.namespace, name, digest)
        identity = _Identity(
            namespace=self._config.namespace, name=name, uid=job.metadata.uid, fingerprint=digest
        )
        return ExecutionRef(
            backend="kubernetes",
            target=self._config.api_url,
            external_id=identity.model_dump_json(),
        )

    def _identity(self, ref: ExecutionRef) -> _Identity:
        try:
            identity = _Identity.model_validate_json(ref.external_id)
        except ValidationError:
            raise ExecutionError("invalid_reference") from None
        if (
            ref.backend != "kubernetes"
            or ref.target != self._config.api_url
            or identity.namespace != self._config.namespace
        ):
            raise ExecutionError("target_mismatch")
        return identity

    async def inspect(self, ref: ExecutionRef) -> ExecutionStatus:
        identity = self._identity(ref)
        response = await self._request("GET", identity.name)
        if response.status_code == 404:
            return ExecutionStatus(state="missing", reason="job_missing", retryable=True)
        if not response.is_success:
            raise ExecutionError("job_conflict")
        job = _parse(response, identity.namespace, identity.name, identity.fingerprint)
        if job.metadata.uid != identity.uid:
            raise ExecutionError("job_conflict")
        return _status(job)

    async def cancel(self, ref: ExecutionRef) -> None:
        identity = self._identity(ref)
        result = await self._request(
            "DELETE",
            identity.name,
            {
                "apiVersion": "v1",
                "kind": "DeleteOptions",
                "preconditions": {"uid": identity.uid},
                "propagationPolicy": "Foreground",
            },
        )
        if result.status_code == 409:
            raise ExecutionError("job_conflict")

    async def cleanup(self, ref: ExecutionRef) -> None:
        await self.cancel(ref)


@asynccontextmanager
async def kubernetes_backend(
    config: KubernetesConfig, ca_file: str = f"{SERVICE_ACCOUNT_DIR}/ca.crt"
) -> AsyncGenerator[KubernetesBackend]:
    try:
        context = await asyncio.to_thread(ssl.create_default_context, cafile=ca_file)
    except OSError:
        raise ExecutionError("kubernetes_ca") from None
    async with httpx.AsyncClient(verify=context, trust_env=False) as client:
        yield KubernetesBackend(config, client)
