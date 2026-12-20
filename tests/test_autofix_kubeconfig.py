import base64
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from erivo.adapters.autofix.kubeconfig import MAX_BYTES, Credentials, parse_kubeconfig
from erivo.domains.autofix.runtime import ExecutionError

TOKEN = "selected-service-account.token_value.jwt"
SERVER = "https://cluster.example:6443/k8s/clusters/dev"
CONFIG = f"""apiVersion: v1
kind: Config
preferences: {{}}
extensions: []
clusters:
- name: other
  cluster: {{server: https://other.example}}
- name: selected
  cluster:
    server: {SERVER}/
    extensions: []
users:
- name: other
  user: {{token: other-token}}
- name: selected-user
  user:
    token: {TOKEN}
contexts:
- name: other
  context: {{user: other, cluster: other}}
- name: preferred
  context:
    user: selected-user
    cluster: selected
    namespace: ignored
current-context: preferred
"""


def _pem():
    key = Ed25519PrivateKey.generate()
    owner = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test")])
    now = datetime.now(UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(owner)
        .issuer_name(owner)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, None)
        .public_bytes(serialization.Encoding.PEM)
    )


def _with_ca(data):
    return CONFIG.replace("    extensions: []", f"    certificate-authority-data: {data}")


def _reject(text, reason="invalid_kubeconfig"):
    with pytest.raises(ExecutionError) as caught:
        parse_kubeconfig(text)
    assert caught.value.reason == reason
    assert str(caught.value) == reason
    assert caught.value.__context__ is None
    assert not caught.value.retryable
    assert TOKEN not in repr(caught.value)


@pytest.mark.parametrize(
    "server",
    [
        SERVER,
        "https://10.0.0.1:443",
        "https://kubernetes.default.svc",
        "https://[2001:db8::5]:6443/cluster-dev",
        "https://localhost",
    ],
)
def test_select_current_context(server):
    credentials = parse_kubeconfig(CONFIG.replace(SERVER, server))
    assert credentials.server == server
    assert credentials.token.get_secret_value() == TOKEN
    assert credentials.ca_pem == ""
    assert TOKEN not in repr(credentials)
    assert TOKEN not in credentials.model_dump_json()
    assert "namespace" not in credentials.model_dump()


def test_embedded_ca_bundle():
    pem = _pem() + _pem()
    credentials = parse_kubeconfig(_with_ca(base64.b64encode(pem).decode()))
    assert credentials.ca_pem == pem.decode()
    assert "CERTIFICATE" not in repr(credentials)
    for invalid in [b"certificate", pem + b"other", pem + b"-----BEGIN PRIVATE KEY-----", b"\xff"]:
        _reject(_with_ca(base64.b64encode(invalid).decode()))
    _reject(_with_ca("not_base64!"))


@pytest.mark.parametrize(
    "value",
    [
        "http://host",
        "https://",
        "https://user@host",
        "https://user:secret@host",
        "https://host?query",
        "https://host#frag",
        "https://host:99999",
        "https://host:0",
        "https://[::1]suffix",
        "https://host:foo",
        "https://host/a/../b",
        "https://host/a/%2e%2e/b",
        "https://host//b",
        "https://host/./b",
        "https://host\\evil",
        "https://bad..example",
        "https://10.10.999.1",
        "https://host/?",
    ],
)
def test_untrusted_servers(value):
    _reject(CONFIG.replace(SERVER, value))
    with pytest.raises(ValidationError):
        Credentials(server=value, token=TOKEN)


@pytest.mark.parametrize(
    "key",
    [
        "tokenFile: /unsafe",
        "client-certificate: /unsafe",
        "client-key: /unsafe",
        "client-certificate-data: invalid",
        "client-key-data: invalid",
        "username: unexpected",
        "password: unexpected",
        "auth-provider: {name: plugin}",
        "exec: {command: /unsafe}",
        "as: admin",
        "as-groups: [system:masters]",
        "as-user-extra: {foo: [admin]}",
        "extensions: [{name: plugin}]",
    ],
)
def test_forbidden_auth_sources(key):
    _reject(
        CONFIG.replace(f"token: {TOKEN}", f"token: {TOKEN}\n    {key}"), "service_account_required"
    )
    _reject(CONFIG.replace("token: other-token", key), "service_account_required")


@pytest.mark.parametrize(
    "key",
    [
        "insecure-skip-tls-verify: true",
        "tls-server-name: other",
        "proxy-url: https://proxy.example",
        "certificate-authority: /unsafe",
        "extensions: [{name: plugin}]",
    ],
)
def test_reject_cluster_overrides(key):
    _reject(CONFIG.replace("    extensions: []", f"    {key}"))


@pytest.mark.parametrize(
    "text",
    [
        CONFIG.replace("v1", "v2"),
        CONFIG.replace("kind: Config", "kind: Secret"),
        CONFIG.replace("current-context: preferred", ""),
        CONFIG.replace("user: selected-user", "user: user"),
        CONFIG.replace("cluster: selected", "cluster: missing"),
        CONFIG.replace("name: selected-user", "name: other"),
        CONFIG.replace("name: preferred", "name: other"),
        CONFIG.replace("name: selected\n", "name: other\n"),
        CONFIG.replace(TOKEN, "|\n      invalid\n      token"),
        CONFIG.replace(TOKEN, "*missing"),
        CONFIG.replace(TOKEN, "&key test"),
        CONFIG.replace(TOKEN, "!!str secret"),
        CONFIG.replace(TOKEN, "!Custom secret"),
        CONFIG.replace(TOKEN, f'{TOKEN}\n    "token": shadow'),
        CONFIG + "current-context: other\n",
        CONFIG + "---\n" + CONFIG,
        CONFIG + "<<: {kind: Config}\n",
        CONFIG + "unexpected: " + "[" * 2000 + "]" * 2000,
        CONFIG + "extra: [" + ",".join(["item"] * 3000) + "]",
        CONFIG + "#" + ("й" * 33000),
        CONFIG + "#" + ("a" * MAX_BYTES),
        CONFIG.replace(TOKEN, '"' + TOKEN),
        CONFIG.replace(TOKEN, r'"\UFFFFFFFF"'),
    ],
)
def test_invalid_file_does_not_leak_error_context(text):
    _reject(text)


def test_unsuitable_credential():
    _reject(CONFIG.replace(f"token: {TOKEN}", 'token: ""'), "service_account_required")
    _reject(CONFIG.replace(f"token: {TOKEN}", "extensions: []"), "service_account_required")
    with pytest.raises(ValidationError) as caught:
        Credentials.model_validate({"server": SERVER, "token": TOKEN + "\r\n", "other": "value"})
    assert TOKEN not in str(caught.value)
