import time
from unittest.mock import AsyncMock

import httpx
import pyotp
import pytest

from erivo.core.settings import Settings
from erivo.domains.identity.service import IdentityService
from erivo.runners.api import create_app

ACCOUNT = {"email": "owner@example.com", "password": "for-testing-only"}


@pytest.fixture
async def account(tmp_path, monkeypatch, request):
    sender = AsyncMock()
    monkeypatch.setattr("erivo.domains.identity.notification.aiosmtplib.send", sender)
    app = create_app(
        Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/account.db",
            VALKEY_URL="",
            SERVER_ROLE="api",
            FILE_STORAGE_PATH=str(tmp_path),
            ENABLE_USER_REGISTRATION=False,
            EMAIL_URL="smtps://mail.example.com",
        )
    )
    async with app.router.lifespan_context(app):
        identity = await app.state.container.get(IdentityService)
        await identity.create_user(**ACCOUNT, is_superuser=getattr(request, "param", False))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/api/0/",
        ) as client:
            response = await client.post("auth/login/", json=ACCOUNT)
            client.headers["Authorization"] = "Bearer " + response.json()["token"]
            yield client, sender


@pytest.mark.parametrize("account", [True, False], indirect=True, ids=["superuser", "owner"])
async def test_owner_can_invite_members(account):
    client, _ = account
    await client.post("organizations/", json={"name": "Acme", "slug": "acme"})
    org = await client.get("organizations/acme/")
    assert org.json()["role"] == "owner"
    invite = await client.post("organizations/acme/members/", json={"email": "new@example.com"})
    assert invite.status_code == 201


@pytest.mark.parametrize("role", ["member", "manager"])
async def test_invite_only_registration(account, role):
    client, sender = account
    await client.post("organizations/", json={"name": "Acme", "slug": "acme"})
    invited = {"email": "team@example.com", "password": "safe-test-password"}
    response = await client.post(
        "organizations/acme/members/", json={"email": invited["email"], "role": role}
    )
    assert response.status_code == 201
    token = response.json()["token"]
    assert token in sender.await_args.args[0].get_content()
    client.headers.clear()
    assert (await client.post("auth/register/", json=invited)).status_code == 403
    wrong_email = dict(invited, email="wrong@example.com", invitation=token)
    assert (await client.post("auth/register/", json=wrong_email)).status_code == 404
    body = dict(invited, invitation=token)
    created = await client.post("auth/register/", json=body)
    assert created.status_code == 201
    assert created.json()["is_superuser"] is False
    assert (await client.post("auth/register/", json=body)).status_code == 404
    login = await client.post("auth/login/", json=invited)
    client.headers["Authorization"] = "Bearer " + login.json()["token"]
    org = await client.get("organizations/acme/")
    assert org.json()["role"] == role
    invite = await client.post("organizations/acme/members/", json={"email": "new@example.com"})
    assert invite.status_code == 403


async def test_recovery_revokes_access_and_prevents_reuse(account):
    client, sender = account
    response = await client.post("auth/tokens/", json={"name": "automation", "expires_in_days": 3})
    token = response.json()["token"]
    for email in ("missing@example.com", ACCOUNT["email"]):
        response = await client.post("auth/password/request/", json={"email": email})
        assert response.status_code == 202
    sender.assert_awaited_once()
    content = sender.await_args.args[0].get_content()
    link_token = content.split("reset-password#")[1].split()[0]
    reset = {"token": link_token, "password": "new-credentials"}
    assert (await client.post("auth/password/reset/", json=reset)).status_code == 204
    assert (await client.post("auth/password/reset/", json=reset)).status_code == 404
    assert (await client.get("auth/me/")).status_code == 401
    client.headers["Authorization"] = "Bearer " + token
    assert (await client.get("auth/me/")).status_code == 401
    assert (await client.post("auth/login/", json=ACCOUNT)).status_code == 401
    new = dict(ACCOUNT, password=reset["password"])
    assert (await client.post("auth/login/", json=new)).status_code == 200


async def test_factor_verification_and_replay(account):
    client, _ = account
    password = {"password": ACCOUNT["password"]}
    setup = await client.post("auth/security/setup/", json=password)
    secret = setup.json()["secret"]
    generator = pyotp.TOTP(secret)
    now = int(time.time())
    initial = dict(password, code=generator.at(now - 30))
    assert (await client.post("auth/security/enable/", json=initial)).status_code == 204
    missing = await client.post("auth/login/", json=ACCOUNT)
    assert missing.json()["code"] == "code_required"
    sign_in = dict(ACCOUNT, code=generator.at(now))
    assert (await client.post("auth/login/", json=sign_in)).status_code == 200
    assert (await client.post("auth/login/", json=sign_in)).status_code == 400
    disable = dict(password, code=generator.at(now + 30))
    assert (await client.post("auth/security/disable/", json=disable)).status_code == 204
    assert (await client.post("auth/login/", json=ACCOUNT)).status_code == 200


async def test_bulk_logout_preserves_scoped_tokens(account):
    client, _ = account
    assert (
        await client.post("auth/tokens/", json={"name": "root", "scopes": ["*"]})
    ).status_code == 403
    token = (await client.post("auth/tokens/", json={"name": "CI"})).json()["token"]
    assert (await client.post("auth/sessions/end/")).status_code == 204
    assert (await client.get("auth/me/")).status_code == 401
    client.headers["Authorization"] = "Bearer " + token
    assert (await client.get("auth/me/")).status_code == 200
    assert (await client.post("auth/sessions/end/")).status_code == 403
