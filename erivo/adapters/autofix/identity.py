"""Require a Kubernetes-authenticated ServiceAccount, independent of kubeconfig aliases."""

import re

import httpx
from pydantic import BaseModel, Field, ValidationError

from erivo.domains.autofix.runtime import ExecutionError

REVIEW_PATH = "/apis/authentication.k8s.io/v1/selfsubjectreviews"
_NAME = re.compile(r"system:serviceaccount:([a-z0-9][-a-z0-9]*):([a-z0-9][-a-z0-9.]*)")


class _User(BaseModel):
    username: str
    uid: str = Field(min_length=1)
    groups: list[str]


class _Status(BaseModel):
    user_info: _User = Field(alias="userInfo")


class _Review(BaseModel):
    status: _Status


async def verify_service_account(
    client: httpx.AsyncClient, token: str, *, api_url: str = ""
) -> str:
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        raise ExecutionError("service_account_required")
    try:
        response = await client.post(
            api_url.rstrip("/") + REVIEW_PATH,
            headers={"Authorization": f"Bearer {token}"},
            json={"apiVersion": "authentication.k8s.io/v1", "kind": "SelfSubjectReview"},
            timeout=10,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        raise ExecutionError("kubernetes_unavailable", retryable=True) from None
    if response.status_code in (401, 403):
        raise ExecutionError("kubernetes_denied")
    if not response.is_success:
        raise ExecutionError("kubernetes_unavailable", retryable=response.status_code >= 500)
    try:
        user = _Review.model_validate_json(response.content).status.user_info
    except ValidationError:
        raise ExecutionError("service_account_required") from None
    match = _NAME.fullmatch(user.username)
    if not match or not {
        "system:serviceaccounts",
        f"system:serviceaccounts:{match[1]}",
        "system:authenticated",
    }.issubset(user.groups):
        raise ExecutionError("service_account_required")
    return user.username
