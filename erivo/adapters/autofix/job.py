"""Validate execution profiles and build Kubernetes Job manifests without I/O."""

import hashlib
import math
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from erivo.domains.autofix.runtime import ExecutionError, ExecutionSpec

SERVICE_ACCOUNT_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
_SCRATCH = "/tmp"  # noqa: S108 - dedicated in-memory volume inside the disposable Pod.
OWNER_LABEL = "app.kubernetes.io/name"
RUNNER_ACCOUNT = "erivo-autofix-runner"
EXECUTION_LABEL = "erivo.io/execution-id"
SPEC_DIGEST = "erivo.io/spec-sha256"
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
    token_file: str = f"{SERVICE_ACCOUNT_DIR}/token"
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
        "serviceAccountName": RUNNER_ACCOUNT,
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


def build_job(config: KubernetesConfig, spec: ExecutionSpec) -> dict[str, Any]:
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
    labels = {OWNER_LABEL: RUNNER_ACCOUNT, EXECUTION_LABEL: spec.execution_id.hex}
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "namespace": config.namespace,
            "name": f"erivo-af-{spec.execution_id.hex}",
            "labels": labels,
            "annotations": {SPEC_DIGEST: digest},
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
