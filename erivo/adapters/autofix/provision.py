"""Create missing AutoFix resources, refusing ownership or policy conflicts."""

import asyncio
import hashlib
import re
import socket
from copy import deepcopy
from functools import cache
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Literal, TypeGuard
from urllib.parse import urlsplit

import httpx
import yaml

from erivo.adapters.autofix.identity import verify_service_account
from erivo.domains.autofix.runtime import ExecutionError

type Object = dict[str, Any]
type SmokeStatus = Literal["checking", "ready", "failed"]

_OWNER = "erivo.io/deployment-id"
_WORKER = "erivo-autofix-worker"
_ROOT = Path(__file__).resolve().parents[3] / "deploy" / "autofix"
_RESOURCES = {
    "ServiceAccount": "serviceaccounts",
    "Role": "roles",
    "RoleBinding": "rolebindings",
    "ResourceQuota": "resourcequotas",
    "LimitRange": "limitranges",
    "NetworkPolicy": "networkpolicies",
    "Job": "jobs",
}
_NAMESPACES = "/api/v1/namespaces"


def _validate(namespace: str, deployment_id: str | None = None) -> None:
    if (
        namespace == "default"
        or namespace.startswith("kube-")
        or not re.fullmatch(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?", namespace)
    ):
        raise ExecutionError("kubernetes_invalid_namespace")
    if deployment_id is not None and not re.fullmatch(
        r"[A-Za-z0-9]([A-Za-z0-9_.-]{0,61}[A-Za-z0-9])?", deployment_id
    ):
        raise ExecutionError("kubernetes_owner_conflict")


@cache
def _template(name: str) -> list[Object]:
    return list(yaml.safe_load_all((_ROOT / name).read_text(encoding="utf-8")))


def _resources(namespace: str, deployment_id: str, smoke_id: str, *, runtime: bool) -> list[Object]:
    _validate(namespace, deployment_id)
    manifests = ["namespace.yaml", "runtime.yaml", "smoke.yaml"] if runtime else ["namespace.yaml"]
    docs: list[Object] = []
    try:
        for filename in manifests:
            docs.extend(deepcopy(_template(filename)))
        for doc in docs:
            meta = doc["metadata"]
            meta.setdefault("labels", {})[_OWNER] = deployment_id
            if doc["kind"] == "Namespace":
                meta["name"] = namespace
                continue
            meta["namespace"] = namespace
            if doc["kind"] == "RoleBinding":
                for subject in doc["subjects"]:
                    subject["namespace"] = namespace
            if doc["kind"] == "Job":
                suffix = hashlib.sha256(smoke_id.encode()).hexdigest()[:32]
                meta["name"] = f"erivo-af-smoke-{suffix}"
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError):
        raise ExecutionError("kubernetes_manifest_error") from None
    return docs


def _collection(resource: Object) -> str:
    kind = resource["kind"]
    if kind == "Namespace":
        return _NAMESPACES
    version = resource["apiVersion"]
    api = "/api/v1" if version == "v1" else f"/apis/{version}"
    return f"{api}/namespaces/{resource['metadata']['namespace']}/{_RESOURCES[kind]}"


async def _request(
    client: httpx.AsyncClient,
    path: str,
    body: Object | None = None,
    *,
    token: str | None = None,
) -> httpx.Response:
    try:
        response = await client.request(
            "GET" if body is None else "POST",
            path,
            headers={"Authorization": f"Bearer {token}"} if token is not None else {},
            json=body,
            follow_redirects=False,
            timeout=10,
        )
    except httpx.HTTPError:
        raise ExecutionError("kubernetes_unavailable", retryable=True) from None
    status = response.status_code
    if response.is_success or status in (404, 409):
        return response
    if status in (401, 403):
        raise ExecutionError("kubernetes_denied")
    if status in (408, 429) or status >= 500:
        raise ExecutionError("kubernetes_unavailable", retryable=True)
    raise ExecutionError("kubernetes_rejected")


def _object(value: Any) -> TypeGuard[Object]:
    return isinstance(value, dict)


def _array(value: Any) -> TypeGuard[list[Any]]:
    return isinstance(value, list)


def _data(response: httpx.Response) -> Object:
    if not response.is_success:
        raise ExecutionError("kubernetes_rejected")
    try:
        data = response.json()
    except ValueError:
        raise ExecutionError("kubernetes_invalid_response") from None
    if not _object(data):
        raise ExecutionError("kubernetes_invalid_response")
    return data


def _matches(desired: Any, observed: Any) -> bool:
    """Allow server defaults, but never additional entries in access lists."""
    if _object(desired):
        return _object(observed) and all(
            _matches(value, observed.get(key)) for key, value in desired.items()
        )
    if _array(desired):
        if not desired and observed is None:  # Kubernetes omits empty ingress rules.
            return True
        return (
            _array(observed)
            and len(desired) == len(observed)
            and all(_matches(left, right) for left, right in zip(desired, observed, strict=True))
        )
    return desired == observed


def _check(desired: Object, observed: Object) -> None:
    meta = observed.get("metadata")
    if not _object(meta):
        raise ExecutionError("kubernetes_invalid_response")
    labels = meta.get("labels")
    if not _object(labels) or labels.get(_OWNER) != desired["metadata"]["labels"][_OWNER]:
        raise ExecutionError("kubernetes_owner_conflict")
    if not _matches(desired, observed):
        raise ExecutionError("kubernetes_config_drift")
    if meta.get("deletionTimestamp") and desired["kind"] != "Job":
        raise ExecutionError("kubernetes_config_drift")
    # Extra selectors or quota scopes can silently exclude the runner Pods.
    if desired["kind"] == "NetworkPolicy":
        policy: Object = {"ingress": [], **observed["spec"]}
        if desired["spec"] != policy:
            raise ExecutionError("kubernetes_config_drift")
    if desired["kind"] == "ResourceQuota" and desired["spec"] != observed["spec"]:
        raise ExecutionError("kubernetes_config_drift")
    if desired["kind"] == "Role" and desired["rules"] != observed["rules"]:
        raise ExecutionError("kubernetes_config_drift")


async def _ensure(client: httpx.AsyncClient, resource: Object, *, token: str | None = None) -> None:
    collection = _collection(resource)
    path = f"{collection}/{resource['metadata']['name']}"
    response = await _request(client, path, token=token)
    if response.status_code == 404:
        response = await _request(client, collection, resource, token=token)
        if response.status_code == 409:  # A concurrent connection won the create race.
            response = await _request(client, path, token=token)
    _check(resource, _data(response))


async def worker_token(
    client: httpx.AsyncClient, namespace: str, *, deployment_id: str | None = None
) -> str:
    """Obtain and verify a 10-minute worker token. Never modify the bootstrap headers."""
    _validate(namespace, deployment_id)
    if deployment_id is not None:
        desired = await asyncio.to_thread(_resources, namespace, deployment_id, "", runtime=False)
        _check(desired[0], _data(await _request(client, f"{_NAMESPACES}/{namespace}")))
    response = await _request(
        client,
        f"{_NAMESPACES}/{namespace}/serviceaccounts/{_WORKER}/token",
        {
            "apiVersion": "authentication.k8s.io/v1",
            "kind": "TokenRequest",
            "spec": {"expirationSeconds": 600},
        },
    )
    status = _data(response).get("status")
    token = status.get("token") if _object(status) else None
    if not isinstance(token, str) or not token or not token.isascii() or not token.isprintable():
        raise ExecutionError("kubernetes_invalid_response")
    account = await verify_service_account(client, token)
    if account != f"system:serviceaccount:{namespace}:{_WORKER}":
        raise ExecutionError("kubernetes_worker_identity")
    return token


async def _gateway_rule(url: str) -> Object:
    # Only the trusted installation setting may determine egress, never kubeconfig data.
    try:
        endpoint = urlsplit(url)
        host = endpoint.hostname
        if not host or endpoint.scheme != "https" or endpoint.username is not None:
            raise ValueError
        port = endpoint.port or 443
        service = re.fullmatch(r"[a-z0-9-]+[.]([a-z0-9-]+)[.]svc(?:[.]cluster[.]local)?", host)
        peers: list[Object] = []
        if service:
            peers.append(
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": service[1]}
                    },
                    "podSelector": {
                        "matchLabels": {"app.kubernetes.io/name": "erivo-autofix-gateway"}
                    },
                }
            )
        else:
            records = await asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
            for raw in sorted({str(record[4][0]) for record in records}):
                address = ip_address(raw)
                if (
                    address.is_link_local
                    or address.is_unspecified
                    or address.is_loopback
                    or address.is_multicast
                ):
                    raise ValueError
                peers.append({"ipBlock": {"cidr": f"{address}/{address.max_prefixlen}"}})
        if not peers:
            raise ValueError
    except (ValueError, OSError):
        raise ExecutionError("kubernetes_gateway_unavailable") from None
    return {"to": peers, "ports": [{"port": port, "protocol": "TCP"}]}


async def provision(
    client: httpx.AsyncClient,
    namespace: str,
    deployment_id: str,
    smoke_id: str,
    *,
    gateway_url: str = "",
) -> None:
    """Create the namespace first. Never adopt, patch or delete existing objects."""
    resources = await asyncio.to_thread(
        _resources, namespace, deployment_id, smoke_id, runtime=True
    )
    *setup, smoke = resources
    if gateway_url:
        policy = next(doc for doc in setup if doc["kind"] == "NetworkPolicy")
        policy["spec"]["egress"][-1] = await _gateway_rule(gateway_url)
    for resource in setup:
        await _ensure(client, resource)
    token = await worker_token(client, namespace, deployment_id=deployment_id)
    await _ensure(client, smoke, token=token)


async def smoke_status(
    client: httpx.AsyncClient, namespace: str, deployment_id: str, smoke_id: str
) -> SmokeStatus:
    resources = await asyncio.to_thread(
        _resources, namespace, deployment_id, smoke_id, runtime=True
    )
    smoke = resources[-1]
    token = await worker_token(client, namespace, deployment_id=deployment_id)
    path = f"{_collection(smoke)}/{smoke['metadata']['name']}"
    response = await _request(client, path, token=token)
    if response.status_code == 404:
        return "failed"
    job = _data(response)
    _check(smoke, job)
    if job["metadata"].get("deletionTimestamp"):
        return "failed"
    status = job.get("status", {})
    conditions = status.get("conditions", []) if _object(status) else None
    if not _array(conditions):
        raise ExecutionError("kubernetes_invalid_response")
    terminal = {
        item.get("type")
        for item in conditions
        if _object(item) and item.get("status") == "True" and isinstance(item.get("type"), str)
    }
    if "Failed" in terminal:
        return "failed"
    return "ready" if "Complete" in terminal else "checking"
