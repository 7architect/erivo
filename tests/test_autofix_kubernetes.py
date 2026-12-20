import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from erivo.adapters.autofix.kubernetes import (
    ContainerProfile,
    KubernetesBackend,
    KubernetesConfig,
    kubernetes_backend,
)
from erivo.domains.autofix.runtime import (
    ExecutionError,
    ExecutionRef,
    ExecutionSpec,
)

AGENT = "registry.local:5000/images/agent@sha256:" + "a" * 64
CHECKS = "checks@sha256:" + "b" * 64


def reviewed(handle):
    def wrapped(request):
        if request.url.path.endswith("/selfsubjectreviews"):
            assert request.headers["authorization"] in {
                "Bearer worker-credential",
                "Bearer rotated",
            }
            return httpx.Response(
                201,
                json={
                    "status": {
                        "userInfo": {
                            "username": "system:serviceaccount:default:worker",
                            "uid": "id",
                            "groups": [
                                "system:authenticated",
                                "system:serviceaccounts",
                                "system:serviceaccounts:default",
                            ],
                        }
                    }
                },
            )
        return handle(request)

    return httpx.MockTransport(wrapped)


@pytest.fixture
def config(tmp_path: Path) -> KubernetesConfig:
    path = tmp_path / "auth"
    path.write_text("worker-credential\n")
    return KubernetesConfig(
        namespace="erivo-autofix",
        gateway_url="https://autofix.example.com/gateway/",
        token_file=str(path),
        profiles={"python-313": ContainerProfile(agent_image=AGENT, checks_image=CHECKS)},
    )


@pytest.fixture
def spec() -> ExecutionSpec:
    return ExecutionSpec(
        execution_id=uuid4(),
        run_id=101,
        attempt=1,
        phase="agent",
        profile="python-313",
        deadline=datetime.now(UTC) + timedelta(minutes=10),
        token=SecretStr("temporary-secret"),
    )


@pytest.mark.parametrize(("phase", "image"), [("agent", AGENT), ("checks", CHECKS)])
async def test_create_and_recover_after_timeout(config, spec, phase, image):
    spec = spec.model_copy(update={"phase": phase})
    path = "/apis/batch/v1/namespaces/erivo-autofix/jobs"
    name = f"erivo-af-{spec.execution_id.hex}"
    job = {}
    requests = []

    def handle(request):
        requests.append(request.method)
        assert request.headers["authorization"] == "Bearer worker-credential"
        if request.method == "POST":
            assert request.url.path == path
            if job:
                return httpx.Response(409)
            job.update(json.loads(request.content))
            job["metadata"]["uid"] = "uid-1"
            raise httpx.ReadTimeout("lost response")
        assert request.url.path == f"{path}/{name}"
        return httpx.Response(200, json=job)

    async with httpx.AsyncClient(transport=reviewed(handle)) as client:
        backend = KubernetesBackend(config, client)
        ref = await backend.ensure(spec)
        assert ref == await backend.ensure(spec)
        assert requests == ["POST", "GET", "POST", "GET"]
        assert "temporary-secret" not in repr(spec) + spec.model_dump_json() + ref.model_dump_json()
        assert "worker-credential" not in json.dumps(job)
        assert ref == ExecutionRef.model_validate(ref.model_dump(mode="json"))
        assert job["metadata"]["name"] == name
        settings = job["spec"]
        assert settings["backoffLimit"] == 0
        assert 0 < settings["activeDeadlineSeconds"] <= 600
        assert settings["ttlSecondsAfterFinished"] == 3600
        pod = settings["template"]["spec"]
        assert pod["serviceAccountName"] == "erivo-autofix-runner"
        assert not pod["automountServiceAccountToken"]
        assert pod["securityContext"]["runAsNonRoot"]
        assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        assert pod["volumes"][0]["emptyDir"]["medium"] == "Memory"
        (container,) = pod["containers"]
        assert container["image"] == image
        assert container["securityContext"]["readOnlyRootFilesystem"]
        assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
        assert "command" not in container and "args" not in container
        assert {env["name"]: env["value"] for env in container["env"]} == {
            "ERIVO_RUN_ID": "101",
            "ERIVO_EXECUTION_ID": str(spec.execution_id),
            "ERIVO_EXECUTION_TOKEN": "temporary-secret",
            "ERIVO_GATEWAY_URL": "https://autofix.example.com/gateway",
            "ERIVO_PHASE": phase,
            "HOME": "/tmp",
        }
        with pytest.raises(ExecutionError, match="job_conflict"):
            await backend.ensure(spec.model_copy(update={"attempt": 2}))
        job["metadata"]["labels"].clear()
        with pytest.raises(ExecutionError, match="job_conflict"):
            await backend.ensure(spec)


async def test_observe_lifecycle_and_delete_by_uid(config, spec):
    job = {}
    deleted = False

    def handle(request):
        nonlocal deleted
        if request.method == "POST":
            job.update(json.loads(request.content))
            job["metadata"]["uid"] = "original"
            return httpx.Response(201, json=job)
        assert request.headers["authorization"] == "Bearer rotated"
        if deleted:
            return httpx.Response(404)
        if request.method == "DELETE":
            body = json.loads(request.content)
            assert body["propagationPolicy"] == "Foreground"
            assert body["preconditions"] == {"uid": "original"}
            if job["metadata"]["uid"] != body["preconditions"]["uid"]:
                return httpx.Response(409)
            deleted = True
            return httpx.Response(202)
        return httpx.Response(200, json=job)

    async with httpx.AsyncClient(transport=reviewed(handle)) as client:
        backend = KubernetesBackend(config, client)
        ref = await backend.ensure(spec)
        await asyncio.to_thread(Path(config.token_file).write_text, "rotated")
        assert (await backend.inspect(ref)).state == "pending"
        job["status"] = {"active": 1}
        assert (await backend.inspect(ref)).state == "running"
        condition = {"type": "Failed", "status": "True", "reason": "DeadlineExceeded"}
        job["status"] = {"conditions": [condition]}
        failure = await backend.inspect(ref)
        assert failure.state == "failed" and failure.reason == "deadline_exceeded"
        condition["type"] = "Complete"
        assert (await backend.inspect(ref)).state == "succeeded"
        job["metadata"]["deletionTimestamp"] = datetime.now(UTC).isoformat()
        assert (await backend.inspect(ref)).state == "cancelled"
        job["metadata"]["uid"] = "replacement"
        with pytest.raises(ExecutionError, match="job_conflict"):
            await backend.inspect(ref)
        with pytest.raises(ExecutionError, match="job_conflict"):
            await backend.cancel(ref)
        assert not deleted
        job["metadata"]["uid"] = "original"
        await backend.cancel(ref)
        assert deleted
        assert (await backend.inspect(ref)).state == "missing"
        await backend.cleanup(ref)
        with pytest.raises(ExecutionError, match="target_mismatch"):
            await backend.cleanup(ref.model_copy(update={"target": "https://other"}))


@pytest.mark.parametrize("code", [302, 403, 422, 429, 500])
async def test_errors_do_not_disclose_credentials_or_create_duplicate_jobs(config, spec, code):
    methods = []

    def handle(request):
        methods.append(request.method)
        assert request.url.host == "kubernetes.default.svc"
        return httpx.Response(code, headers={"Location": "https://elsewhere"}, text="secret")

    async with httpx.AsyncClient(transport=reviewed(handle), follow_redirects=True) as client:
        backend = KubernetesBackend(config, client)
        with pytest.raises(ExecutionError) as err:
            await backend.ensure(spec)
        assert "secret" not in str(err.value)
        assert err.value.retryable == (code in (429, 500))
        assert methods == (["POST", "GET"] if err.value.retryable else ["POST"])


async def test_invalid_config_or_attempt_never_reaches_cluster(config, spec):
    with pytest.raises(ValidationError):
        ContainerProfile(agent_image="image:latest", checks_image=CHECKS)
    for field, value in (
        ("namespace", "default"),
        ("namespace", "kube-system"),
        ("namespace", "erivo/other"),
        ("api_url", "http://insecure"),
        ("gateway_url", "https://key@host"),
    ):
        with pytest.raises(ValidationError):
            KubernetesConfig.model_validate({**config.model_dump(), field: value})
    with pytest.raises(ExecutionError, match="kubernetes_ca"):
        async with kubernetes_backend(config, ca_file=config.token_file + ".invalid"):
            pytest.fail("invalid CA accepted")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail())) as client:
        backend = KubernetesBackend(config, client)
        with pytest.raises(ExecutionError, match="deadline_exceeded"):
            await backend.ensure(spec.model_copy(update={"deadline": datetime.now(UTC)}))
        with pytest.raises(ExecutionError, match="profile_unavailable"):
            await backend.ensure(spec.model_copy(update={"profile": "unknown"}))


async def test_operator_profile_limits(config, spec):
    config.profiles[spec.profile] = ContainerProfile(
        agent_image=AGENT,
        checks_image=CHECKS,
        cpu_millis=500,
        memory_mib=1024,
        disk_mib=256,
    )

    def create(request):
        data = json.loads(request.content)
        pod = data["spec"]["template"]["spec"]
        assert pod["containers"][0]["resources"]["limits"] == {
            "cpu": "500m",
            "memory": "1024Mi",
            "ephemeral-storage": "256Mi",
        }
        assert pod["volumes"][0]["emptyDir"]["sizeLimit"] == "256Mi"
        data["metadata"]["uid"] = "created"
        return httpx.Response(201, json=data)

    async with httpx.AsyncClient(transport=reviewed(create)) as client:
        await KubernetesBackend(config, client).ensure(spec)


async def test_no_job_with_personal_token(config, spec):
    def personal(request):
        assert request.url.path.endswith("/selfsubjectreviews")
        return httpx.Response(
            201,
            json={
                "status": {
                    "userInfo": {
                        "username": "admin",
                        "uid": "id",
                        "groups": ["system:masters", "system:authenticated"],
                    }
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(personal)) as client:
        with pytest.raises(ExecutionError, match="service_account_required"):
            await KubernetesBackend(config, client).ensure(spec)
