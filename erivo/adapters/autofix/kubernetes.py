"""AutoFix Job control through the namespace-scoped Kubernetes batch/v1 API."""

import asyncio
import hashlib
import math
import ssl
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from erivo.adapters.autofix.identity import verify_service_account
from erivo.domains.autofix.runtime import (
    ExecutionError,
    ExecutionRef,
    ExecutionSpec,
    ExecutionStatus,
)

_SA = "/var/run/secrets/kubernetes.io/serviceaccount"
_SCRATCH = "/tmp"  # noqa: S108 - dedicated in-memory volume inside the disposable Pod.
_OWNER = "app.kubernetes.io/name"
_RUNNER = "erivo-autofix-runner"
_EXECUTION = "erivo.io/execution-id"
_DIGEST = "erivo.io/spec-sha256"
type Image = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9_.:-]+(?:/[a-z0-9._:-]+)*@sha256:[a-f0-9]{64}$")
]
type DNSLabel = Annotated[str, Field(max_length=63, pattern="^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")]


class ContainerProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    agent_image: Image
    checks_image: Image
    cpu_millis: int = Field(default=2000, ge=250, le=8000)
    memory_mib: int = Field(default=2048, ge=256, le=8192)
    disk_mib: int = Field(default=1024, ge=64, le=8192)


class KubernetesConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    namespace: DNSLabel
    gateway_url: str
    profiles: dict[str, ContainerProfile] = Field(min_length=1)
    api_url: str = "https://kubernetes.default.svc"
    token_file: str = f"{_SA}/token"
    runtime_class: DNSLabel | None = None

    @field_validator("namespace")
    @classmethod
    def dedicated_namespace(cls, value: str) -> str:
        if value == "default" or value.startswith("kube-"):
            raise ValueError("AutoFix needs a dedicated namespace")
        return value

    @field_validator("api_url", "gateway_url")
    @classmethod
    def https_endpoint(cls, value: str) -> str:
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("Use an HTTPS endpoint without credentials, query or fragment")
        return value.rstrip("/")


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


def _pod(
    config: KubernetesConfig, spec: ExecutionSpec, profile: ContainerProfile
) -> dict[str, Any]:
    env = {
        "HOME": _SCRATCH,
        "ERIVO_GATEWAY_URL": config.gateway_url,
        "ERIVO_RUN_ID": str(spec.run_id),
        "ERIVO_EXECUTION_ID": str(spec.execution_id),
        "ERIVO_EXECUTION_TOKEN": spec.token.get_secret_value(),
        "ERIVO_PHASE": spec.phase,
    }
    container = {
        "name": spec.phase,
        "image": profile.agent_image if spec.phase == "agent" else profile.checks_image,
        "env": [{"name": key, "value": value} for key, value in env.items()],
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        },
        "resources": {
            "requests": {"cpu": "250m", "memory": "256Mi", "ephemeral-storage": "64Mi"},
            "limits": {
                "cpu": f"{profile.cpu_millis}m",
                "memory": f"{profile.memory_mib}Mi",
                "ephemeral-storage": f"{profile.disk_mib}Mi",
            },
        },
        "volumeMounts": [{"name": "scratch", "mountPath": _SCRATCH}],
    }
    return {
        "serviceAccountName": _RUNNER,
        "automountServiceAccountToken": False,
        "enableServiceLinks": False,
        "restartPolicy": "Never",
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": 10001,
            "runAsGroup": 10001,
            "fsGroup": 10001,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [container],
        "volumes": [
            {
                "name": "scratch",
                "emptyDir": {"medium": "Memory", "sizeLimit": f"{profile.memory_mib // 4}Mi"},
            }
        ],
        **({"runtimeClassName": config.runtime_class} if config.runtime_class else {}),
    }


def _manifest(config: KubernetesConfig, spec: ExecutionSpec) -> dict[str, Any]:
    seconds = math.ceil((spec.deadline - datetime.now(UTC)).total_seconds())
    if seconds <= 0:
        raise ExecutionError("deadline_exceeded")
    profile = config.profiles.get(spec.profile)
    if not profile:
        raise ExecutionError("profile_unavailable")
    # The absolute deadline is stable across retries. The countdown in a new POST isn't.
    stable = (
        spec.model_dump_json(),
        profile.model_dump_json(),
        config.gateway_url,
        config.runtime_class,
    )
    digest = hashlib.sha256(repr(stable).encode()).hexdigest()
    labels = {_OWNER: _RUNNER, _EXECUTION: spec.execution_id.hex}
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "namespace": config.namespace,
            "name": f"erivo-af-{spec.execution_id.hex}",
            "labels": labels,
            "annotations": {_DIGEST: digest},
        },
        "spec": {
            "parallelism": 1,
            "completions": 1,
            "backoffLimit": 0,
            "activeDeadlineSeconds": seconds,
            "ttlSecondsAfterFinished": 3600,
            "template": {"metadata": {"labels": labels}, "spec": _pod(config, spec, profile)},
        },
    }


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
        or info.labels.get(_OWNER) != _RUNNER
        or info.labels.get(_EXECUTION) != name.removeprefix("erivo-af-")
        or info.annotations.get(_DIGEST) != digest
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
        body = _manifest(self._config, spec)
        name = body["metadata"]["name"]
        digest = body["metadata"]["annotations"][_DIGEST]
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
    config: KubernetesConfig, ca_file: str = f"{_SA}/ca.crt"
) -> AsyncGenerator[KubernetesBackend]:
    try:
        context = await asyncio.to_thread(ssl.create_default_context, cafile=ca_file)
    except OSError:
        raise ExecutionError("kubernetes_ca") from None
    async with httpx.AsyncClient(verify=context, trust_env=False) as client:
        yield KubernetesBackend(config, client)
