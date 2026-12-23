from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from sqlalchemy import select

from erivo.api.errors import install_errors
from erivo.core.crypto import SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.audit.models import AuditEntry
from erivo.domains.autofix.controller import router
from erivo.domains.autofix.models import AutoFixConfig
from erivo.domains.autofix.settings import AutoFixSettingsService
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.projects.models import Project
from erivo.domains.teams.models import PrivateProject

MANAGER = AuthenticatedUser(1, "manager@example.com", False, 1, ["*"])
MEMBER = AuthenticatedUser(2, "member@example.com", False, 2, ["*"])
SETTINGS = "/api/0/projects/org/project/autofix/"
HISTORY = "/api/0/issues/12/autofix/"
BODY = {
    "version": 0,
    "mode": "analyze",
    "consent": True,
    "provider": "openai",
    "model": "model",
    "profile": "python-313",
    "harness": "hermes",
    "verification": "runner",
    "api_key": "provider-key",
}


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'autofix.db'}",
        AUTOFIX_GITHUB_BINDINGS={42: (1234, 5678)},
        AUTOFIX_GITHUB_APP_ID=1,
        AUTOFIX_GITHUB_PRIVATE_KEY="placeholder",
        AUTOFIX_GATEWAY_URL="https://gateway.local/internal/autofix",
        AUTOFIX_PROFILES={
            "python-313": {
                "agent_image": "agent@sha256:" + "1" * 64,
                "checks_image": "checks@sha256:" + "2" * 64,
            }
        },
        SECRET_KEY="test-secret" * 4,
    )
    database = Database(settings)
    service = AutoFixSettingsService(database, SecretBox(settings.SECRET_KEY), settings)
    current = [MANAGER]

    class Dependencies(Provider):
        @provide(scope=Scope.REQUEST)
        def user(self) -> AuthenticatedUser:
            return current[0]

        @provide(scope=Scope.APP)
        def autofix(self) -> AutoFixSettingsService:
            return service

    app = FastAPI()
    install_errors(app)
    app.include_router(router, prefix="/api/0")
    container = make_async_container(Dependencies())
    setup_dishka(container, app)
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Org", slug="org"))
            session.add_all(
                User(id=u.id, email=u.email, password_hash="unused") for u in (MANAGER, MEMBER)
            )
            await session.flush()
            session.add_all(
                [
                    Membership(organization_id=1, user_id=1, role="manager"),
                    Membership(organization_id=1, user_id=2, role="member"),
                    Project(
                        id=42,
                        organization_id=1,
                        name="Test",
                        slug="project",
                        settings={
                            "repository": {
                                "provider": "github",
                                "url": "https://github.com/org/project",
                            }
                        },
                    ),
                ]
            )
            await session.flush()
            now = datetime.now(UTC)
            session.add(
                Issue(
                    id=12,
                    project_id=42,
                    short_id=1,
                    title="Error",
                    culprit="",
                    level="error",
                    platform="python",
                    type="error",
                    meta={},
                    first_seen=now,
                    last_seen=now,
                )
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as api:
            yield api, service, database, settings, current
    finally:
        await container.close()
        await database.dispose()


async def test_configured_key_rotation_and_revocation(resources):
    api, service, database, settings, _ = resources
    defaults = (await api.get(SETTINGS)).json()
    assert defaults["mode"] == "disabled" and defaults["profiles"] == ["python-313"]
    assert defaults["github_bound"] and not defaults["has_api_key"]
    assert await service.runtime(42) is None
    assert (await api.post(HISTORY)).status_code == 409
    response = await api.put(SETTINGS, json=BODY)
    assert response.status_code == 200
    assert "provider-key" not in response.text
    assert response.json()["has_api_key"] and response.json()["version"] == 1
    assert (await api.get(SETTINGS)).json() == response.json()
    async with database.session() as session:
        config = await session.get(AutoFixConfig, 42)
        assert config.encrypted_key.startswith("enc:")
        assert "provider-key" not in str(config.options)
        assert (await session.scalar(select(AuditEntry))).detail == {"fields": ["settings"]}
    runtime = await service.runtime(42)
    assert runtime.repository == "org/project" and runtime.installation_id == 1234
    assert runtime.api_key == "provider-key" and runtime.api_key not in repr(runtime)
    assert (await api.put(SETTINGS, json=BODY)).status_code == 409
    kept = {**BODY, "version": 1, "api_key": None}
    assert (await api.put(SETTINGS, json=kept)).status_code == 200
    assert (await service.runtime(42)).api_key == "provider-key"
    change = {**kept, "provider": "anthropic", "version": 2}
    assert (await api.put(SETTINGS, json=change)).status_code == 422
    assert (await service.runtime(42)).provider == "openai"
    assert (await api.put(SETTINGS, json={**change, "api_key": "other-key"})).status_code == 200
    assert (await service.runtime(42)).api_key == "other-key"
    settings.AUTOFIX_GITHUB_BINDINGS.clear()
    assert await service.runtime(42) is None
    revoked = await api.put(
        SETTINGS, json={**change, "version": 3, "mode": "disabled", "api_key": ""}
    )
    assert not revoked.json()["has_api_key"] and revoked.json()["mode"] == "disabled"


async def test_invalid_settings_do_not_expose_credentials(resources):
    api, _, _, settings, _ = resources
    for update in [
        {"consent": False},
        {"consent": "yes"},
        {"profile": "unknown"},
        {"api_key": "enc:provider-key"},
        {"api_key": "provider-key\n"},
        {"model": "invalid model"},
        {"provider": "unsupported"},
        {"api_key": ""},
        {"base_url": "https://attacker.invalid"},
        {"installation_id": 1},
    ]:
        response = await api.put(SETTINGS, json={**BODY, **update})
        assert response.status_code == 422
        assert "provider-key" not in response.text
    settings.AUTOFIX_GITHUB_BINDINGS.clear()
    assert (await api.put(SETTINGS, json=BODY)).status_code == 422
    assert (await api.get(SETTINGS)).json()["version"] == 0


async def test_manual_run_and_visibility(resources):
    api, _, database, _, current = resources
    assert (
        await api.put(SETTINGS, json={**BODY, "mode": "draft_pr", "provider": "openrouter"})
    ).status_code == 200
    assert (await api.get(HISTORY)).json() == {"mode": "draft_pr", "can_start": True, "items": []}
    run = (await api.post(HISTORY)).json()
    assert run["status"] == "queued" and run["trigger"] == "manual"
    assert run["created_at"].endswith("Z")
    assert (await api.post(HISTORY)).json() == run
    history = (await api.get(HISTORY)).json()
    assert history["items"] == [run] and not history["can_start"]
    assert not {"state", "lease_token", "options", "encrypted_key"}.intersection(run)
    current[0] = replace(MANAGER, scopes=["event:read", "project:read"])
    assert (await api.get(SETTINGS)).status_code == 200
    assert (await api.put(SETTINGS, json=BODY)).status_code == 403
    assert (await api.post(HISTORY)).status_code == 403
    current[0] = MEMBER
    assert (await api.get(SETTINGS)).status_code == 403
    assert (await api.put(SETTINGS, json=BODY)).status_code == 403
    assert (await api.post(HISTORY)).status_code == 403
    assert (await api.get(HISTORY)).status_code == 200
    async with database.transaction() as session:
        session.add(PrivateProject(project_id=42))
    assert (await api.get(HISTORY)).status_code == 404


async def test_project_changes_invalidate_consent(resources):
    api, service, database, settings, _ = resources
    assert (await api.put(SETTINGS, json=BODY)).status_code == 200
    settings.AUTOFIX_GITHUB_BINDINGS[42] = (1234, 5679)
    assert await service.runtime(42) is None
    settings.AUTOFIX_GITHUB_BINDINGS[42] = (1234, 5678)
    assert await service.runtime(42)
    async with database.transaction() as session:
        project = await session.get(Project, 42)
        project.settings = {**project.settings, "scrub": {"ip": True}}
    assert await service.runtime(42) is None
    assert (await api.post(HISTORY)).status_code == 409
    assert (await api.put(SETTINGS, json={**BODY, "version": 1})).status_code == 200
    async with database.transaction() as session:
        project = await session.get(Project, 42)
        project.settings = {
            "repository": {**project.settings["repository"], "branch": "dev"},
            "scrub": {"ip": True},
        }
    assert await service.runtime(42) is None
    assert (await api.get(SETTINGS)).json()["mode"] == "disabled"


async def test_configuration_update_revokes_existing_runs(resources):
    api, _, _, _, _ = resources
    assert (await api.put(SETTINGS, json=BODY)).status_code == 200
    run = (await api.post(HISTORY)).json()
    assert (await api.put(SETTINGS, json=BODY)).status_code == 409
    assert (await api.get(HISTORY)).json()["items"] == [run]
    changed = await api.put(SETTINGS, json={**BODY, "version": 1, "mode": "disabled"})
    assert changed.status_code == 200
    history = (await api.get(HISTORY)).json()
    assert not history["can_start"] and history["items"][0]["id"] == run["id"]
    assert history["items"][0]["status"] == "cancelled"
    assert history["items"][0]["reason"] == "configuration_changed"
    assert (await api.post(HISTORY)).status_code == 409


async def test_refuse_provider_key_with_development_secret(resources):
    api, _, _, settings, _ = resources
    settings.SECRET_KEY = "development-only-change-me"
    assert (await api.put(SETTINGS, json=BODY)).status_code == 503
    assert (
        await api.put(SETTINGS, json={**BODY, "mode": "disabled", "api_key": ""})
    ).status_code == 200


async def test_lite_without_gateway_can_only_use_native_text(resources):
    api, service, _, settings, _ = resources
    settings.AUTOFIX_GATEWAY_URL = ""
    assert (await api.put(SETTINGS, json=BODY)).status_code == 422
    assert (await api.post(HISTORY)).status_code == 409
    native = {
        **BODY,
        "mode": "suggest",
        "harness": "native",
        "profile": "",
        "verification": "static",
    }
    assert (await api.put(SETTINGS, json={**native, "verification": "runner"})).status_code == 422
    assert (await api.put(SETTINGS, json=native)).status_code == 200
    assert (await service.runtime(42)).mode == "suggest"


async def test_compatible_endpoint_change_requires_new_key_and_consent(resources):
    api, service, _, settings, _ = resources
    settings.AUTOFIX_COMPATIBLE_URL = "https://first.example/v1"
    body = {**BODY, "provider": "compatible", "compatible_url": settings.AUTOFIX_COMPATIBLE_URL}
    assert (await api.put(SETTINGS, json=body)).status_code == 200
    settings.AUTOFIX_COMPATIBLE_URL = "https://second.example/v1"
    assert await service.runtime(42) is None
    view = (await api.get(SETTINGS)).json()
    assert not view["has_api_key"] and not view["consent"]
    body["version"] = 1
    assert (await api.put(SETTINGS, json=body)).status_code == 409
    body["compatible_url"] = view["compatible_url"]
    assert (await api.put(SETTINGS, json={**body, "api_key": None})).status_code == 422
    assert (await api.put(SETTINGS, json={**body, "api_key": "new-key"})).status_code == 200
