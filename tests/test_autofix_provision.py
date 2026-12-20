"""Provisioning exercises against a stateful Kubernetes API double, without credentials."""

import json
from pathlib import Path

import httpx
import pytest
import yaml

from erivo.adapters.autofix.identity import REVIEW_PATH
from erivo.adapters.autofix.provision import provision, smoke_status, worker_token
from erivo.domains.autofix.runtime import ExecutionError

NS = "erivo-autofix-test-project"
OWNER = "test-deployment"
LABEL = "erivo.io/deployment-id"
WORKER = "erivo-autofix-worker"
NAMESPACE = f"/api/v1/namespaces/{NS}"
TOKEN = f"{NAMESPACE}/serviceaccounts/{WORKER}/token"
JOBS = f"/apis/batch/v1/namespaces/{NS}/jobs"
ROLE = f"/apis/rbac.authorization.k8s.io/v1/namespaces/{NS}/roles/{WORKER}"


class Cluster:
    def __init__(self):
        self.objects = {}
        self.calls = []
        self.account = WORKER
        self.race = False
        self.replace_owner = False
        self.generations = 0
        self.token = ""

    def client(self):
        return httpx.AsyncClient(
            base_url="https://api.example.test",
            headers={"Authorization": "Bearer bootstrap"},
            transport=httpx.MockTransport(self.handle),
        )

    def issue(self, data):
        assert data["spec"] == {"expirationSeconds": 600}
        assert data["kind"] == "TokenRequest"
        self.generations += 1
        self.token = f"temporary-{self.generations}"
        return httpx.Response(201, json={"status": {"token": self.token}})

    def handle(self, request):
        path = request.url.path
        method = request.method
        self.calls.append((method, path))
        assert method in ("GET", "POST")
        job = path == JOBS or path.startswith(f"{JOBS}/")
        if job or path == REVIEW_PATH:
            assert self.token
            assert request.headers["Authorization"] == f"Bearer {self.token}"
        else:
            assert request.headers["Authorization"] == "Bearer bootstrap"
        if method == "GET":
            if path not in self.objects:
                return httpx.Response(404)
            return httpx.Response(200, json=self.objects[path])
        data = json.loads(request.content)
        if path == TOKEN:
            return self.issue(data)
        if path == REVIEW_PATH:
            user = {
                "username": f"system:serviceaccount:{NS}:{self.account}",
                "groups": [
                    "system:authenticated",
                    "system:serviceaccounts",
                    f"system:serviceaccounts:{NS}",
                ],
                "uid": self.account,
            }
            return httpx.Response(201, json={"status": {"userInfo": user}})
        meta = data["metadata"]
        assert meta["labels"][LABEL] == OWNER
        assert "bootstrap" not in request.content.decode()
        assert "temporary-" not in request.content.decode()
        if path != "/api/v1/namespaces":
            assert f"/namespaces/{NS}/" in path
            assert meta["namespace"] == NS
        name = f"{path}/{meta['name']}"
        assert name not in self.objects
        self.objects[name] = data
        meta["uid"] = str(len(self.objects))
        if data["kind"] == "NetworkPolicy":
            data["spec"].pop("ingress")  # Empty slice is omitted by Kubernetes.
        if self.race:
            if self.replace_owner:
                meta["labels"][LABEL] = "other"
            return httpx.Response(409)
        return httpx.Response(201, json=data)


async def test_provision_resources_and_reconnect():
    api = Cluster()
    async with api.client() as client:
        await provision(client, NS, OWNER, "first")
        assert len(api.objects) == 9
        ns = api.objects[NAMESPACE]
        assert ns["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"
        assert api.objects[ROLE]["rules"] == [
            {"apiGroups": ["batch"], "resources": ["jobs"], "verbs": ["get", "create", "delete"]}
        ]
        binding = api.objects[ROLE.replace("/roles/", "/rolebindings/")]
        assert binding["subjects"] == [{"kind": "ServiceAccount", "name": WORKER, "namespace": NS}]
        runner = api.objects[f"{NAMESPACE}/serviceaccounts/erivo-autofix-runner"]
        assert not runner["automountServiceAccountToken"]
        assert f"{NAMESPACE}/resourcequotas/erivo-autofix" in api.objects
        assert f"{NAMESPACE}/limitranges/erivo-autofix" in api.objects
        assert (
            f"/apis/networking.k8s.io/v1/namespaces/{NS}/networkpolicies/erivo-autofix-runner"
            in api.objects
        )
        api.calls.clear()
        await provision(client, NS, OWNER, "first")
        assert [path for verb, path in api.calls if verb == "POST"] == [TOKEN, REVIEW_PATH]
        await provision(client, NS, OWNER, "second")
        assert len(api.objects) == 10
        assert sum(name.startswith(f"{JOBS}/erivo-af-smoke-") for name in api.objects) == 2
        assert api.generations == 3
        assert client.headers["Authorization"] == "Bearer bootstrap"


async def test_concurrent_create_and_status_polling():
    api = Cluster()
    api.race = True
    async with api.client() as client:
        await provision(client, NS, OWNER, "first")
        job = next(obj for obj in api.objects.values() if obj["kind"] == "Job")
        assert await smoke_status(client, NS, OWNER, "first") == "checking"
        condition = {"type": "Complete", "status": "False"}
        job["status"] = {"conditions": [condition]}
        assert await smoke_status(client, NS, OWNER, "first") == "checking"
        condition["status"] = "True"
        assert await smoke_status(client, NS, OWNER, "first") == "ready"
        condition["type"] = "Failed"
        assert await smoke_status(client, NS, OWNER, "first") == "failed"
        job["metadata"]["labels"][LABEL] = "other"
        with pytest.raises(ExecutionError, match="kubernetes_owner_conflict"):
            await smoke_status(client, NS, OWNER, "first")
        assert await smoke_status(client, NS, OWNER, "missing") == "failed"
        assert api.generations == 7
        assert api.calls.count(("POST", JOBS)) == 1


async def test_conflicting_namespace_create_stops_before_mutating_namespace():
    api = Cluster()
    api.race = True
    api.replace_owner = True
    async with api.client() as client:
        with pytest.raises(ExecutionError, match="kubernetes_owner_conflict"):
            await provision(client, NS, OWNER, "first")
        assert list(api.objects) == [NAMESPACE]
        with pytest.raises(ExecutionError, match="kubernetes_owner_conflict"):
            await worker_token(client, NS, deployment_id=OWNER)
        assert api.generations == 0


async def test_refuse_legacy_unlabelled_namespace():
    api = Cluster()
    api.objects[NAMESPACE] = {"metadata": {"name": NS}}
    async with api.client() as client:
        with pytest.raises(ExecutionError, match="kubernetes_owner_conflict"):
            await provision(client, NS, OWNER, "first")
        assert api.calls == [("GET", NAMESPACE)]


async def test_refuse_role_drift_or_foreign_owner():
    api = Cluster()
    async with api.client() as client:
        await provision(client, NS, OWNER, "first")
        role = api.objects[ROLE]
        role["rules"][0]["verbs"].append("list")
        with pytest.raises(ExecutionError, match="kubernetes_config_drift"):
            await provision(client, NS, OWNER, "second")
        role["metadata"]["labels"][LABEL] = "other"
        with pytest.raises(ExecutionError, match="kubernetes_owner_conflict"):
            await provision(client, NS, OWNER, "second")
        assert api.generations == 1
        assert api.calls.count(("POST", JOBS)) == 1


async def test_verify_token_identity_before_using_worker():
    api = Cluster()
    api.account = "other"
    async with api.client() as client:
        with pytest.raises(ExecutionError, match="kubernetes_worker_identity"):
            await provision(client, NS, OWNER, "first")
        assert api.calls[-1] == ("POST", REVIEW_PATH)
        assert not any(JOBS in path for _, path in api.calls)


@pytest.mark.parametrize("namespace", ["default", "kube-system", "../a", "a/b", "a" * 64])
async def test_invalid_namespace_stops_before_network(namespace):
    api = Cluster()
    async with api.client() as client:
        with pytest.raises(ExecutionError, match="kubernetes_invalid_namespace"):
            await provision(client, namespace, OWNER, "first")
        assert not api.calls


@pytest.mark.parametrize("status", [200, 302, 401, 403, 422, 429, 503])
async def test_worker_errors_never_leak_response_data(status):
    def error(request):
        assert request.url.path == TOKEN
        return httpx.Response(status, text="sensitive-token", headers={"Location": "/redirect"})

    async with httpx.AsyncClient(
        base_url="https://api.example.test",
        transport=httpx.MockTransport(error),
        follow_redirects=True,
    ) as client:
        with pytest.raises(ExecutionError) as exc:
            await worker_token(client, NS)
        assert exc.value.retryable == (status in (429, 503))
        assert "sensitive-token" not in str(exc.value)


def test_bootstrap_example_grants_no_binding_or_escalation():
    path = Path(__file__).parents[1] / "deploy" / "autofix" / "bootstrap-example.yaml"
    (role,) = yaml.safe_load_all(path.read_text())
    assert role["kind"] == "ClusterRole"
    for rule in role["rules"]:
        assert set(rule["verbs"]) <= {"get", "create", "delete"}
        assert not set(rule["resources"]) & {"secrets", "clusterroles", "clusterrolebindings", "*"}
        if "serviceaccounts/token" in rule["resources"]:
            assert rule["resourceNames"] == [WORKER]
        if "namespaces" in rule["resources"] and "get" in rule["verbs"]:
            assert rule["resourceNames"] == ["erivo-autofix-sandbox"]


async def test_policy_cannot_exclude_runner_pods_and_disable_egress_controls():
    api = Cluster()
    async with api.client() as client:
        await provision(client, NS, OWNER, "first")
        policy = next(obj for obj in api.objects.values() if obj["kind"] == "NetworkPolicy")
        policy["spec"]["podSelector"]["matchLabels"]["extra"] = "unrelated-pod"
        with pytest.raises(ExecutionError, match="kubernetes_config_drift"):
            await provision(client, NS, OWNER, "second")
        assert api.generations == 1


@pytest.mark.parametrize(
    "endpoint,peer,port",
    [
        ("https://203.0.113.10/internal/autofix", {"ipBlock": {"cidr": "203.0.113.10/32"}}, 443),
        (
            "https://api.erivo.svc.cluster.local:8443/internal/autofix",
            {
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "erivo"}},
                "podSelector": {"matchLabels": {"app.kubernetes.io/name": "erivo-autofix-gateway"}},
            },
            8443,
        ),
    ],
)
async def test_gateway_only_egress(endpoint, peer, port):
    cluster = Cluster()
    async with cluster.client() as client:
        await provision(client, NS, OWNER, "smoke", gateway_url=endpoint)
    policy = next(o for o in cluster.objects.values() if o["kind"] == "NetworkPolicy")
    dns, gateway = policy["spec"]["egress"]
    assert dns["ports"][0]["port"] == 53
    assert gateway == {"to": [peer], "ports": [{"protocol": "TCP", "port": port}]}


async def test_bad_gateway_never_creates_namespace():
    cluster = Cluster()
    async with cluster.client() as client:
        with pytest.raises(ExecutionError, match="gateway_unavailable"):
            await provision(client, NS, OWNER, "smoke", gateway_url="https://127.0.0.1")
    assert not cluster.calls
