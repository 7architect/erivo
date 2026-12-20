import asyncio
import base64
import hashlib
import time
import zlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pyotp
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from dishka import Provider, Scope, make_async_container
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fakeredis import FakeAsyncRedis
from fastapi import FastAPI, Request
from lxml import etree
from signxml import XMLSigner
from sqlalchemy import delete

from erivo.api.errors import DomainError, install_errors
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.repository import IdentityRepository
from erivo.domains.identity.service import IdentityService
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.sso.controller import router
from erivo.domains.sso.saml import verify_response
from erivo.domains.sso.schemas import BrowserFlow
from erivo.domains.sso.service import SsoService

ORIGIN = "https://erivo.test"
ISSUER = "https://oidc.test/tenant"
SAML_ISSUER = "urn:test:idp"
SAML_IDP = "https://saml.test/redirect"
CLIENT_ID = "test-client"
CLIENT_SECRET = "fixture/secret"
ACS = ORIGIN + "/api/0/auth/sso/saml/callback/"
OIDC_ACS = ORIGIN + "/api/0/auth/sso/oidc/callback/"
COOKIE = "__Host-erivo-sso"
AUTH = "auth/sso/"
ORG = "organizations/acme/sso/bindings/"
NS_ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"
NS_PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
DSIG = "{http://www.w3.org/2000/09/xmldsig#}"
PERSISTENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent"


def _signing_material():
    now = datetime.now(UTC)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "SSO test fixture only")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture(scope="module")
def signing_material():
    return _signing_material()


@pytest.fixture(scope="module")
def other_signing_material():
    return _signing_material()


def signed_saml(signing_material, request_id, *, sign_response=False, **override):
    key, cert = signing_material
    now = datetime.now(UTC)
    at = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    expiry = override.get("expiry", (now + timedelta(minutes=3)).isoformat().replace("+00:00", "Z"))
    root = etree.fromstring(
        f"""
      <samlp:Response xmlns:samlp="{NS_PROTOCOL}" xmlns:saml="{NS_ASSERTION}"
        ID="_response" Version="2.0" IssueInstant="{at}"
        InResponseTo="{request_id}" Destination="{override.get("destination", ACS)}">
        <saml:Issuer>{SAML_ISSUER}</saml:Issuer>
        <samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/>
        </samlp:Status>
        <saml:Assertion ID="_assertion" Version="2.0" IssueInstant="{at}">
          <saml:Issuer>{override.get("issuer", SAML_ISSUER)}</saml:Issuer>
          <saml:Subject>
            <saml:NameID Format="{override.get("format", PERSISTENT)}">saml-subject</saml:NameID>
            <saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
              <saml:SubjectConfirmationData Recipient="{override.get("recipient", ACS)}"
                NotOnOrAfter="{expiry}" InResponseTo="{override.get("correlation", request_id)}"/>
            </saml:SubjectConfirmation>
          </saml:Subject>
          <saml:Conditions NotOnOrAfter="{expiry}">
            <saml:AudienceRestriction>
              <saml:Audience>{override.get("audience", ACS)}</saml:Audience>
            </saml:AudienceRestriction>
          </saml:Conditions>
          <saml:AuthnStatement AuthnInstant="{at}">
            <saml:AuthnContext>
              <saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport</saml:AuthnContextClassRef>
            </saml:AuthnContext>
          </saml:AuthnStatement>
        </saml:Assertion>
      </samlp:Response>
    """.encode()
    )
    assertion = root.find(f"{{{NS_ASSERTION}}}Assertion")
    target = root if sign_response else assertion
    # XML DSig belongs immediately after the Issuer in the SAML schema.
    target.insert(1, etree.Element(DSIG + "Signature", Id="placeholder"))
    signer = XMLSigner(c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#")
    signed = signer.sign(target, key=key, cert=cert, reference_uri=target.get("ID"))
    if sign_response:
        return signed
    root.replace(assertion, signed)
    return root


def encode_xml(root):
    return base64.b64encode(etree.tostring(root)).decode()


@pytest.fixture
async def sso(tmp_path, signing_material, other_signing_material):
    key, cert = signing_material
    settings = Settings(
        PUBLIC_URL=ORIGIN,
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/sso.db",
        OIDC_ISSUER=ISSUER,
        OIDC_CLIENT_ID=CLIENT_ID,
        OIDC_CLIENT_SECRET=CLIENT_SECRET,
        SAML_ENTITY_ID=SAML_ISSUER,
        SAML_SSO_URL=SAML_IDP,
        SAML_IDP_CERT=cert.decode(),
    )
    discovery = dict(
        issuer=ISSUER,
        authorization_endpoint="https://oidc.test/auth",
        token_endpoint="https://oidc.test/token",
        jwks_uri="https://oidc.test/jwks",
    )
    authorized = {}
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk.update(kid="test-kid", use="sig")

    def idp(request):
        path = request.url.path
        if path == "/tenant/.well-known/openid-configuration":
            return httpx.Response(200, json=discovery)
        if path == "/jwks":
            return httpx.Response(200, json={"keys": [jwk]})
        assert path == "/token"
        expected = base64.b64encode(b"test-client:fixture%2Fsecret").decode()
        assert request.headers["authorization"] == "Basic " + expected
        form = parse_qs(request.content.decode())
        expected_challenge, claims, algorithm = authorized.pop(form["code"][0])
        verifier = form["code_verifier"][0]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        assert challenge.decode().rstrip("=") == expected_challenge
        assert form["grant_type"] == ["authorization_code"]
        assert form["redirect_uri"] == [OIDC_ACS]
        if algorithm == "HS256":
            signer = "fake-shared-secret" * 2
        elif algorithm == "wrong-key":
            signer, _ = other_signing_material
            algorithm = "RS256"
        else:
            signer = key
        return httpx.Response(
            200,
            json={
                "id_token": jwt.encode(
                    claims,
                    signer,
                    algorithm=algorithm,
                    headers={"kid": "test-kid"},
                )
            },
        )

    async with (
        FakeAsyncRedis() as redis,
        httpx.AsyncClient(transport=httpx.MockTransport(idp)) as upstream,
    ):
        database = Database(settings)
        await database.create_schema()
        box = SecretBox(settings.SECRET_KEY)
        identity = IdentityService(database, redis, settings)
        service = SsoService(database, redis, settings, upstream, box)
        manager = await identity.create_user("manager@test.com", "manager-password")
        member = await identity.create_user("member@test.com", "member-password")
        outsider = await identity.create_user("outsider@test.com", "outside-password")
        async with database.transaction() as session:
            org = Organization(name="Acme", slug="acme")
            session.add(org)
            await session.flush()
            session.add_all(
                [
                    Membership(organization_id=org.id, user_id=manager.id, role="manager"),
                    Membership(organization_id=org.id, user_id=member.id, role="member"),
                ]
            )
        app = FastAPI()
        install_errors(app)
        app.include_router(router, prefix="/api/0")

        provider = Provider()
        provider.provide(lambda: service, provides=SsoService, scope=Scope.APP)

        async def auth(request: Request) -> AuthenticatedUser:
            return await identity.authenticate(
                request.headers.get("authorization", "").removeprefix("Bearer ")
            )

        provider.provide(auth, scope=Scope.REQUEST)
        container = make_async_container(FastapiProvider(), provider)
        setup_dishka(container, app)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN + "/api/0/",
            headers={"origin": ORIGIN},
        ) as client:
            headers = {}
            for label, user in (("manager", manager), ("member", member), ("outsider", outsider)):
                credential = await identity.issue_token(user.id, "session", ["*"])
                headers[label] = {"authorization": f"Bearer {credential.token}"}
            yield client, headers, member, org, database, box, authorized
        await container.close()
        await database.dispose()


async def bind(sso, protocol="oidc", subject="oidc-subject", approve=True):
    client, headers, member, *_ = sso
    result = await client.post(
        ORG,
        json={
            "protocol": protocol,
            "subject": subject,
            "user_id": member.id,
        },
        headers=headers["manager"],
    )
    assert result.status_code == 201, result.text
    binding = result.json()
    assert binding["approved"] is False
    if approve:
        result = await client.post(
            AUTH + f"bindings/{binding['id']}/approve/", headers=headers["member"]
        )
        assert result.status_code == 200 and result.json()["approved"] is True
    return binding


async def oidc_start(sso, code, *, algorithm="RS256", **changes):
    client, *_, authorized = sso
    start = await client.post(AUTH + "oidc/start/")
    assert start.status_code == 200, start.text
    assert (
        "HttpOnly" in start.headers["set-cookie"] and "SameSite=lax" in start.headers["set-cookie"]
    )
    params = {
        name: values[0] for name, values in parse_qs(urlsplit(start.json()["url"]).query).items()
    }
    assert params["code_challenge_method"] == "S256"
    assert params["scope"] == "openid" and params["response_type"] == "code"
    claims = dict(
        iss=ISSUER,
        aud=CLIENT_ID,
        iat=int(time.time()),
        exp=int(time.time()) + 180,
        nonce=params["nonce"],
        sub="oidc-subject",
        email="member@test.com",
    )
    claims.update(changes)
    authorized[code] = (params["code_challenge"], claims, algorithm)
    return {"state": params["state"], "code": code}


def redirect_code(response):
    assert response.status_code == 303
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    parsed = urlsplit(response.headers["location"])
    assert parsed.path == "/login" and parsed.hostname == "erivo.test" and not parsed.query
    return parse_qs(parsed.fragment).get("sso_code", [None])[0]


async def test_oidc_login_state_cookie_csrf_and_single_redemption(sso):
    client, *_ = sso
    assert (await client.get(AUTH + "options/")).json() == {"oidc": True, "saml": True}
    assert (
        await client.post(AUTH + "oidc/start/", headers={"origin": "https://other.test"})
    ).status_code == 403
    await bind(sso)
    params = await oidc_start(sso, "idp-code")
    url = AUTH + "oidc/callback/"
    assert (
        redirect_code(
            await client.get(url, params=params, headers={"cookie": f"{COOKIE}={'x' * 43}"})
        )
        is None
    )
    response = await client.get(url, params=params)
    code = redirect_code(response)
    assert code is not None
    assert redirect_code(await client.get(url, params=params)) is None
    exchange = AUTH + "exchange/"
    assert (
        await client.post(exchange, json={"code": code}, headers={"origin": "null"})
    ).status_code == 403
    assert (
        await client.post(exchange, json={"code": code}, headers={"cookie": f"{COOKIE}={'x' * 43}"})
    ).status_code == 401
    # Both requests carry the same original browser cookie; only one gets a session.
    replies = await asyncio.gather(*(client.post(exchange, json={"code": code}) for _ in range(2)))
    assert sorted(result.status_code for result in replies) == [200, 401]
    result = next(response for response in replies if response.status_code == 200)
    assert result.json()["name"] == "session" and result.json()["scopes"] == ["*"]
    token = result.json()["token"]
    assert (
        await client.get(AUTH + "bindings/", headers={"authorization": f"Bearer {token}"})
    ).json()[0]["subject"] == "oidc-subject"
    assert COOKIE not in client.cookies


@pytest.mark.parametrize(
    "changes",
    [
        {"nonce": "wrong"},
        {"iss": "https://other.test"},
        {"iss": "https://oidc.test"},
        {"aud": "other-client"},
        {"aud": [CLIENT_ID, "other-client"]},
        {"azp": "other-client"},
        {"exp": 1},
        {"iat": 1},
        {"nbf": 4_000_000_000},
        {"algorithm": "HS256"},
        {"algorithm": "wrong-key"},
        {"sub": "unknown"},
    ],
)
async def test_oidc_rejects_bad_token_or_unbound_subject(sso, changes):
    client, *_ = sso
    await bind(sso)
    params = await oidc_start(sso, "idp-code", **changes)
    assert redirect_code(await client.get(AUTH + "oidc/callback/", params=params)) is None


async def test_binding_privileges_approval_and_removal_invalidate_exchange(sso):
    client, headers, member, org, database, *_ = sso
    pending = await bind(sso, approve=False)
    binding_id = pending["id"]
    approve = AUTH + f"bindings/{binding_id}/approve/"
    assert (await client.get(ORG, headers=headers["member"])).status_code == 403
    assert (await client.get(ORG, headers=headers["outsider"])).status_code == 403
    assert (await client.post(approve, headers=headers["manager"])).status_code == 404
    callback = AUTH + "oidc/callback/"
    assert (
        redirect_code(await client.get(callback, params=await oidc_start(sso, "pending"))) is None
    )
    assert (await client.post(approve, headers=headers["member"])).status_code == 200
    code = redirect_code(await client.get(callback, params=await oidc_start(sso, "approved")))
    assert code is not None
    async with database.transaction() as session:
        await session.execute(
            delete(Membership).where(
                Membership.organization_id == org.id,
                Membership.user_id == member.id,
            )
        )
        await session.flush()
        session.add(Membership(organization_id=org.id, user_id=member.id, role="member"))
    assert (await client.get(AUTH + "bindings/", headers=headers["member"])).json() == []
    await bind(sso)
    assert (await client.post(AUTH + "exchange/", json={"code": code})).status_code == 401


async def test_mfa_is_checked_at_redemption_and_rejects_used_counter(sso):
    client, _, member, _, database, box, _ = sso
    await bind(sso)
    callback = AUTH + "oidc/callback/"
    code = redirect_code(await client.get(callback, params=await oidc_start(sso, "before-mfa")))
    assert code is not None
    secret = pyotp.random_base32()
    async with database.transaction() as session:
        await IdentityRepository(session).add_factor(member.id, box.encrypt(secret), 0)
    exchange = AUTH + "exchange/"
    assert (await client.post(exchange, json={"code": code})).json()["code"] == "code_required"
    otp = pyotp.TOTP(secret).now()
    assert (await client.post(exchange, json={"code": code, "otp": otp})).status_code == 200
    code = redirect_code(await client.get(callback, params=await oidc_start(sso, "after-mfa")))
    assert code is not None
    assert (await client.post(exchange, json={"code": code, "otp": otp})).json()[
        "code"
    ] == "invalid_code"


@pytest.mark.parametrize("sign_response", [True, False])
async def test_saml_sp_initiated_post(sso, signing_material, sign_response):
    client, *_ = sso
    await bind(sso, "saml", "saml-subject")
    start = await client.post(AUTH + "saml/start/")
    assert "SameSite=none" in start.headers["set-cookie"]
    params = parse_qs(urlsplit(start.json()["url"]).query)
    request = etree.fromstring(
        zlib.decompress(base64.b64decode(params["SAMLRequest"][0]), wbits=-15)
    )
    assert request.get("AssertionConsumerServiceURL") == ACS
    saml = signed_saml(signing_material, request.get("ID"), sign_response=sign_response)
    data = {"RelayState": params["RelayState"][0], "SAMLResponse": encode_xml(saml)}
    callback = AUTH + "saml/callback/"
    code = redirect_code(await client.post(callback, data=data))
    assert code is not None
    assert redirect_code(await client.post(callback, data=data)) is None
    assert (await client.post(AUTH + "exchange/", json={"code": code})).status_code == 200


@pytest.mark.parametrize(
    "changes",
    [
        {"audience": "https://other.test"},
        {"destination": "https://other.test"},
        {"recipient": "https://other.test"},
        {"issuer": "urn:other"},
        {"correlation": "_other"},
        {"expiry": "2000-01-01T00:00:00Z"},
        {"format": "urn:email"},
    ],
)
def test_saml_rejects_signed_incorrect_constraints(signing_material, changes):
    _, cert = signing_material
    flow = BrowserFlow(protocol="saml", issuer=SAML_ISSUER, challenge="_request")
    root = signed_saml(signing_material, flow.challenge, **changes)
    with pytest.raises(DomainError, match="invalid or expired"):
        verify_response(encode_xml(root), flow, ACS, cert.decode())


@pytest.mark.parametrize("change", ["tamper", "unsigned", "duplicate", "dtd", "other-cert"])
def test_saml_rejects_untrusted_xml(signing_material, other_signing_material, change):
    _, cert = signing_material
    flow = BrowserFlow(protocol="saml", issuer=SAML_ISSUER, challenge="_request")
    root = signed_saml(signing_material, flow.challenge)
    assertion = root.find(f"{{{NS_ASSERTION}}}Assertion")
    if change == "tamper":
        assertion.find(f".//{{{NS_ASSERTION}}}NameID").text = "tampered"
    elif change == "unsigned":
        assertion.remove(assertion.find(DSIG + "Signature"))
    elif change == "duplicate":
        root.append(etree.fromstring(etree.tostring(assertion)))
    xml = etree.tostring(root)
    if change == "dtd":
        xml = b'<!DOCTYPE Response [<!ENTITY x "entity">]>' + xml
    elif change == "other-cert":
        _, cert = other_signing_material
    with pytest.raises(DomainError, match="invalid or expired"):
        verify_response(base64.b64encode(xml).decode(), flow, ACS, cert.decode())
