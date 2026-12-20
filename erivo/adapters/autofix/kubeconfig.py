"""Import the self-contained, bearer-token subset of Kubernetes client configuration."""

import base64
import re
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

import yaml
from cryptography.x509 import load_pem_x509_certificates
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from yaml.nodes import MappingNode, Node

from erivo.domains.autofix.runtime import ExecutionError

MAX_BYTES = 64 * 1024
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"[A-Za-z0-9._~-]+")
_PEM = re.compile(r"-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\r\n]+-----END CERTIFICATE-----")
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+=*")


def _host(value: str) -> None:
    if ":" in value:
        IPv6Address(value)
    elif re.fullmatch(r"[.0-9]+", value):
        IPv4Address(value)
    elif len(value) > 253 or not all(_LABEL.fullmatch(part) for part in value.split(".")):
        raise ValueError("Invalid server hostname")


def _server(value: str) -> str:
    if not re.fullmatch(r"https://[a-zA-Z0-9.\[\]:_-]+(?:/[a-zA-Z0-9._~/-]*)?", value):
        raise ValueError("Invalid server URL")
    url = urlsplit(value)
    if not url.hostname or url.port == 0 or url.netloc.endswith(":"):
        raise ValueError("Invalid server authority")
    _host(url.hostname)
    if ("[" in url.netloc or "]" in url.netloc) and not re.fullmatch(
        r"\[[\da-fA-F:.]+\](?::\d+)?", url.netloc
    ):
        raise ValueError("Invalid IPv6 authority")
    path = url.path.removesuffix("/")
    for segment in path.split("/")[1:]:
        if segment in (".", "..") or not _PATH.fullmatch(segment):
            raise ValueError("Invalid server path")
    return value.removesuffix("/")


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True, strict=True)

    server: str = Field(max_length=2048, repr=False)
    ca_pem: str = Field(default="", max_length=MAX_BYTES, repr=False)
    token: SecretStr = Field(repr=False, max_length=MAX_BYTES)

    _check_server = field_validator("server")(_server)

    @field_validator("token")
    @classmethod
    def bearer(cls, value: SecretStr) -> SecretStr:
        if not _BEARER.fullmatch(value.get_secret_value()):
            raise ValueError("Invalid bearer token")
        return value

    @field_validator("ca_pem")
    @classmethod
    def certificates(cls, value: str) -> str:
        if value:
            if _PEM.sub("", value).strip():
                raise ValueError("Only PEM certificates are allowed")
            load_pem_x509_certificates(value.encode("ascii"))
        return value


class _Loader(yaml.SafeLoader):
    """Reject links and excessive nesting before composing the YAML tree."""

    _depth = 0
    _count = 0

    def compose_node(self, parent: Any, index: Any) -> Node:
        # types-PyYAML does not annotate the return value of peek_event.
        event = cast(object, self.peek_event())  # pyright: ignore[reportUnknownMemberType]
        self._count += 1
        if (
            self._count > 2048
            or self._depth >= 8
            or getattr(event, "anchor", None) is not None
            or getattr(event, "tag", None) is not None
        ):
            raise ValueError
        self._depth += 1
        node = super().compose_node(parent, index)
        self._depth -= 1
        if node is None or node.tag not in (
            "tag:yaml.org,2002:str",
            "tag:yaml.org,2002:map",
            "tag:yaml.org,2002:seq",
        ):
            raise ValueError
        return node

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        keys: set[str] = set()
        for key, _ in node.value:
            if not isinstance(key.value, str) or key.value in keys:
                raise ValueError
            keys.add(key.value)
        return super().construct_mapping(node, deep=deep)


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


type Name = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"^\S(?:.*\S)?$")]


class _Named(_Strict):
    name: Name


class _Extensible(_Strict):
    extensions: list[object] = Field(default_factory=list[object], max_length=0)


class _ContextData(_Extensible):
    cluster: Name
    user: Name
    namespace: str = ""


class _Context(_Named):
    context: _ContextData


class _ClusterData(_Extensible):
    server: str = Field(max_length=2048)
    certificate: str = Field(default="", alias="certificate-authority-data")

    _check_server = field_validator("server")(_server)


class _Cluster(_Named):
    cluster: _ClusterData


class _User(_Named):
    user: dict[str, object]


class _Config(_Extensible):
    version: Literal["v1"] = Field(alias="apiVersion")
    kind: Literal["Config"]
    current: Name = Field(alias="current-context")
    preferences: dict[str, str] = Field(default_factory=dict, max_length=0)
    clusters: list[_Cluster]
    contexts: list[_Context]
    users: list[_User]


def _select[T: _Named](items: list[T], name: str) -> T:
    indexed = {item.name: item for item in items}
    if len(indexed) != len(items) or name not in indexed:
        raise ValueError
    return indexed[name]


def _extract(config: _Config) -> Credentials:
    context = _select(config.contexts, config.current).context
    cluster = _select(config.clusters, context.cluster).cluster
    user = _select(config.users, context.user).user
    for item in config.users:
        if set(item.user) - {"token", "extensions"} or item.user.get("extensions", []) != []:
            raise ExecutionError("service_account_required")
    token = user.get("token")
    if not isinstance(token, str) or not token:
        raise ExecutionError("service_account_required")
    encoded = cluster.certificate.replace("\r", "").replace("\n", "")
    pem = base64.b64decode(encoded, validate=True).decode("ascii")
    return Credentials(server=cluster.server, ca_pem=pem, token=SecretStr(token))


def parse_kubeconfig(text: str) -> Credentials:
    """Resolve just the selected credentials without executing any client-side actions."""
    try:
        if len(text) > MAX_BYTES or len(text.encode()) > MAX_BYTES:
            raise ValueError
        loader = _Loader(text)
        try:
            return _extract(_Config.model_validate(loader.get_single_data()))
        finally:
            loader.dispose()
    except (ValueError, yaml.YAMLError):
        # Parser diagnostics and validation errors may include credentials. Do not chain them.
        pass
    raise ExecutionError("invalid_kubeconfig")
