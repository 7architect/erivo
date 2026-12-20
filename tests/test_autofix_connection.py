"""End to end API, encrypted state, background check and per-project execution."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import update
from test_autofix_settings import MANAGER, SETTINGS
from test_autofix_settings import resources as resources

from erivo.adapters.autofix.identity import REVIEW_PATH
from erivo.adapters.autofix.kubernetes import ContainerProfile, KubernetesConfig
from erivo.api.errors import install_errors
from erivo.core.crypto import SecretBox
from erivo.domains.autofix.cluster_controller import router
from erivo.domains.autofix.clusters import AutoFixClusters
from erivo.domains.autofix.models import AutoFixCluster
from erivo.domains.autofix.runtime import ExecutionError, ExecutionSpec
from erivo.domains.identity.entities import AuthenticatedUser

PATH = SETTINGS + "kubernetes/"
ADMIN = replace(MANAGER, is_superuser=True)
KUBECONFIG = """
apiVersion: v1
kind: Config
current-context: project
clusters:
- name: test
  cluster: {server: https://api.cluster.test}
contexts:
- name: project
  context: {cluster: test, user: worker}
users:
- name: worker
  user: {token: dedicated-test-credential}
"""
BODY = {"namespace": "af-example", "kubeconfig": KUBECONFIG}


@pytest.fixture
async def api(resources):
    _, _, database, settings, current = resources
    clusters = AutoFixClusters(database, settings, SecretBox(settings.SECRET_KEY))

    class Dependencies(Provider):
        @provide(scope=Scope.REQUEST)
        def user(self) -> AuthenticatedUser:
            return current[0]

        @provide(scope=Scope.APP)
        def service(self) -> AutoFixClusters:
            return clusters

    app = FastAPI()
    app.include_router(router, prefix="/api/0")
    install_errors(app)
    container = make_async_container(Dependencies())
    setup_dishka(container, app)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://local"
        ) as client:
            yield client, clusters, current
    finally:
        await container.close()


def as_account(name):
    return httpx.Response(
        201,
        json={
            "status": {
                "userInfo": {
                    "username": f"system:serviceaccount:af-example:{name}",
                    "uid": "id",
                    "groups": [
                        "system:authenticated",
                        "system:serviceaccounts",
                        "system:serviceaccounts:af-example",
                    ],
                }
            }
        },
    )


async def test_reject_user_without_sending_mutations(api, monkeypatch):
    client, _, current = api
    calls = []

    async def review(self, request, **kwargs):
        calls.append(request.url.path)
        return httpx.Response(
            201,
            json={
                "status": {
                    "userInfo": {"username": "admin", "uid": "id", "groups": ["system:masters"]}
                }
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "_send_single_request", _intercept(review))
    assert (await client.get(PATH)).json()["can_manage"] is False
    assert (await client.put(PATH, json=BODY)).status_code == 403
    current[0] = ADMIN
    assert (await client.put(PATH, json={**BODY, "namespace": "kube-system"})).status_code == 422
    assert not calls
    response = await client.put(PATH, json=BODY)
    assert response.status_code == 422 and response.json()["code"] == "service_account_required"
    assert calls == [REVIEW_PATH]
    assert (await client.get(PATH)).json()["status"] == "unconfigured"


def _intercept(callback):
    original = httpx.AsyncClient._send_single_request

    async def handle(self, request):
        if request.url.host == "api.cluster.test":
            return await callback(self, request)
        return await original(self, request)

    return handle


@pytest.mark.parametrize("outcome", ["ready", "failed", "timeout"])
async def test_upload_and_route_jobs(api, resources, monkeypatch, outcome):
    client, clusters, current = api
    current[0] = ADMIN
    db = resources[2]

    async def review(self, request):
        if request.url.path == REVIEW_PATH:
            assert request.headers["authorization"] == "Bearer dedicated-test-credential"
            return as_account("bootstrap")
        assert request.url.path == "/apis/batch/v1/namespaces/af-example/jobs"
        assert request.headers["authorization"] == "Bearer short-lived"
        import json

        data = json.loads(request.content)
        data["metadata"]["uid"] = "test"
        return httpx.Response(201, json=data)

    async def setup(client, namespace, owner, smoke_id, **kwargs):
        assert namespace == "af-example" and len(smoke_id) == 32 and owner == clusters._owner(42)

    async def status(*args):
        return outcome

    async def worker(client, namespace, *, deployment_id):
        assert deployment_id == clusters._owner(42)
        return "short-lived"

    monkeypatch.setattr(httpx.AsyncClient, "_send_single_request", _intercept(review))
    monkeypatch.setattr("erivo.domains.autofix.clusters.provision", setup)
    monkeypatch.setattr("erivo.domains.autofix.clusters.smoke_status", status)
    monkeypatch.setattr("erivo.domains.autofix.clusters.worker_token", worker)
    response = await client.put(PATH, json=BODY)
    assert response.status_code == 200 and response.json()["status"] == "checking"
    assert "dedicated-test-credential" not in response.text
    async with db.transaction() as session:
        row = await session.get(AutoFixCluster, 42)
        assert row.encrypted_credentials.startswith("enc:")
        assert "dedicated-test-credential" not in row.encrypted_credentials
        if outcome == "timeout":
            await session.execute(
                update(AutoFixCluster).values(updated_at=datetime.now(UTC) - timedelta(minutes=6))
            )
    image = "app@sha256:" + "a" * 64
    default = KubernetesConfig(
        namespace="af-default",
        gateway_url="https://gateway.test",
        profiles={"python-313": ContainerProfile(agent_image=image, checks_image=image)},
    )
    with pytest.raises(ExecutionError, match="not_ready"):
        async with clusters.backend(42, default):
            pytest.fail("checking must block new work")
    await clusters.check_pending()
    view = (await client.get(PATH)).json()
    assert view["service_account"] == "system:serviceaccount:af-example:bootstrap"
    if outcome != "ready":
        assert view["status"] == "failed" and view["reason"] == f"smoke_{outcome}"
        with pytest.raises(ExecutionError, match="not_ready"):
            async with clusters.backend(42, default):
                pytest.fail("must not fall back to default")
        return
    assert view["status"] == "ready"
    async with clusters.backend(42, default) as backend:
        ref = await backend.ensure(
            ExecutionSpec(
                execution_id=uuid4(),
                run_id=1,
                attempt=1,
                phase="agent",
                profile="python-313",
                token=SecretStr("once"),
                deadline=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
        assert ref.target == "https://api.cluster.test"
