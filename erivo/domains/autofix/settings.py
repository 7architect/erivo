import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import orjson

from erivo.adapters.autofix.kubernetes import ContainerProfile, KubernetesConfig
from erivo.api.errors import DomainError
from erivo.core.crypto import ENCRYPTED_PREFIX, SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.audit.models import AuditEvent, AuditField
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.autofix.models import PATCH_TTL, AutoFixConfig, AutoFixRun
from erivo.domains.autofix.repository import AutoFixRepository
from erivo.domains.autofix.schemas import (
    AutoFixHistoryOut,
    AutoFixProvider,
    AutoFixRunOut,
    AutoFixSettingsIn,
    AutoFixSettingsOut,
    Harness,
    Verification,
)
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.investigation.evidence import as_utc
from erivo.domains.issues.access import IssueAccess
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.suspects.provider import configured_repository


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    project_id: int
    version: int
    mode: Literal["analyze", "suggest", "draft_pr"]
    provider: AutoFixProvider
    model: str
    profile: str
    installation_id: int
    repository_id: int
    repository: str
    branch: str
    api_key: str = field(repr=False)
    harness: Harness = "native"
    verification: Verification = "static"
    base_url: str | None = None


@dataclass(frozen=True, slots=True)
class _Binding:
    installation_id: int
    repository_id: int
    repository: str
    branch: str

    def fingerprint(self, project: Project, profile: dict[str, str] | None) -> str:
        data = [self, project.settings.get("scrub"), profile]
        return hashlib.sha256(orjson.dumps(data, option=orjson.OPT_SORT_KEYS)).hexdigest()


def runtime_config(settings: Settings) -> KubernetesConfig:
    if len(settings.SECRET_KEY.strip()) < 32:
        raise ValueError("AutoFix requires a private SECRET_KEY of at least 32 characters")
    if not settings.AUTOFIX_GITHUB_APP_ID or not settings.AUTOFIX_GITHUB_PRIVATE_KEY:
        raise ValueError("Configure the AutoFix GitHub App before enabling scheduling")
    return KubernetesConfig(
        namespace=settings.AUTOFIX_NAMESPACE,
        gateway_url=settings.AUTOFIX_GATEWAY_URL,
        profiles={
            k: ContainerProfile.model_validate(v) for k, v in settings.AUTOFIX_PROFILES.items()
        },
        api_url=settings.AUTOFIX_KUBE_API,
        token_file=settings.AUTOFIX_TOKEN_FILE,
        runtime_class=settings.AUTOFIX_RUNTIME_CLASS,
    )


class AutoFixSettingsService:
    def __init__(self, database: Database, secrets: SecretBox, settings: Settings) -> None:
        self._database = database
        self._secrets = secrets
        self._settings = settings

    def _binding(self, project: Project) -> _Binding | None:
        ids = self._settings.AUTOFIX_GITHUB_BINDINGS.get(project.id)
        repo = configured_repository(project)
        if (
            self._settings.AUTOFIX_GITHUB_APP_ID <= 0
            or not self._settings.AUTOFIX_GITHUB_PRIVATE_KEY.strip()
        ):
            return None
        if not ids or min(ids) < 1 or not repo or repo.provider != "github":
            return None
        return _Binding(*ids, repo.path, repo.branch)

    def _view(self, project: Project, config: AutoFixConfig | None) -> AutoFixSettingsOut:
        profiles = self._settings.AUTOFIX_PROFILES
        binding = self._binding(project)
        options = config.options if config else {}
        compatible_url = self._settings.AUTOFIX_COMPATIBLE_URL or None
        gateway_ready = False
        if self._settings.AUTOFIX_GATEWAY_URL and profiles:
            try:
                runtime_config(self._settings)
            except ValueError:
                pass
            else:
                gateway_ready = True
        result = AutoFixSettingsOut(
            gateway_ready=gateway_ready,
            compatible_url=compatible_url,
            harness=options.get("harness", "hermes" if config else "native"),
            verification=options.get("verification", "runner" if config else "static"),
            version=config.version if config else 0,
            mode="disabled",
            provider=options.get("provider", "openai"),
            model=options.get("model", ""),
            profile=options.get("profile", ""),
            consent=options.get("consent", False),
            has_api_key=bool(config and config.encrypted_key),
            profiles=sorted(profiles),
            github_bound=binding is not None,
        )
        needs_runner = result.harness == "hermes" or result.verification == "runner"
        if result.provider == "compatible" and (
            not compatible_url or options.get("base_url") != compatible_url
        ):
            result.has_api_key = result.consent = False
        if not binding or binding.fingerprint(
            project, profiles.get(result.profile) if needs_runner else None
        ) != options.get("binding"):
            result.consent = False
        if (
            config
            and config.mode in ("analyze", "suggest", "draft_pr")
            and len(self._settings.SECRET_KEY.strip()) >= 32
            and (result.verification != "ci" or config.mode == "draft_pr")
            and project.is_active
            and result.has_api_key
            and result.consent
            and result.model
            and (not needs_runner or (gateway_ready and result.profile in profiles))
        ):
            result.mode = config.mode
        return result

    async def runtime(self, project_id: int) -> RuntimeConfig | None:
        async with self._database.session() as session:
            repository = AutoFixRepository(session)
            project = await repository.project(project_id)
            config = await repository.config(project_id)
            if project is None or not config or not config.encrypted_key:
                return None
            binding = self._binding(project)
            view = self._view(project, config)
            if not binding or view.mode == "disabled":
                return None
            if not config.encrypted_key.startswith(ENCRYPTED_PREFIX):
                return None
            try:
                key = self._secrets.decrypt(config.encrypted_key)
            except ValueError:
                return None
            return RuntimeConfig(
                project_id=project_id,
                version=config.version,
                mode=view.mode,
                provider=view.provider,
                model=view.model,
                profile=view.profile,
                repository=binding.repository,
                branch=binding.branch,
                installation_id=binding.installation_id,
                repository_id=binding.repository_id,
                api_key=key,
                harness=view.harness,
                verification=view.verification,
                base_url=config.options.get("base_url"),
            )

    async def get(self, user: AuthenticatedUser, org: str, project_ref: str) -> AutoFixSettingsOut:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, org, project_ref, write=True)
            config = await AutoFixRepository(session).config(project.id)
            return self._view(project, config)

    def _save(
        self, project: Project, config: AutoFixConfig, body: AutoFixSettingsIn
    ) -> AutoFixSettingsOut:
        if config.version != body.version:
            raise DomainError(409, "autofix_conflict", "AutoFix settings changed, reload first")
        if (body.api_key or body.mode != "disabled") and len(
            self._settings.SECRET_KEY.strip()
        ) < 32:
            raise DomainError(503, "autofix_unavailable", "AutoFix requires a secure secret")
        base_url = self._settings.AUTOFIX_COMPATIBLE_URL if body.provider == "compatible" else None
        if (
            base_url
            and body.compatible_url != base_url
            and (body.api_key or body.mode != "disabled")
        ):
            raise DomainError(409, "autofix_conflict", "Model endpoint changed, reload first")
        if body.api_key is not None:
            key = body.api_key.get_secret_value()
            config.encrypted_key = self._secrets.encrypt(key) if key else None
        elif (
            config.options.get("provider") != body.provider
            or config.options.get("base_url") != base_url
        ):
            config.encrypted_key = None
        binding = self._binding(project)
        needs_runner = body.harness == "hermes" or body.verification == "runner"
        profile = self._settings.AUTOFIX_PROFILES.get(body.profile) if needs_runner else None
        config.version += 1
        config.mode = body.mode
        config.options = {
            "provider": body.provider,
            "base_url": base_url,
            "harness": body.harness,
            "verification": body.verification,
            "model": body.model,
            "profile": body.profile,
            "consent": body.consent,
            "binding": binding.fingerprint(project, profile) if binding else None,
        }
        view = self._view(project, config)
        if view.mode != body.mode:
            raise DomainError(
                422,
                "autofix_unavailable",
                "Configure the AutoFix gateway and runner profile"
                if needs_runner and not view.gateway_ready
                else "Check GitHub, verification, profile, model, key and consent",
            )
        return view

    async def update(
        self, user: AuthenticatedUser, org: str, project_ref: str, body: AutoFixSettingsIn
    ) -> AutoFixSettingsOut:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(user, org, project_ref, write=True)
            repository = AutoFixRepository(session)
            config = await repository.config_for_update(project.id)
            result = self._save(project, config, body)
            await repository.revoke(project.id)
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.PROJECT_UPDATED,
                project.id,
                project_id=project.id,
                fields=(AuditField.SETTINGS,),
            )
            return result

    def _history_item(self, run: AutoFixRun, *, allow_patch: bool) -> AutoFixRunOut:
        item = AutoFixRunOut.model_validate(run)
        history = run.state.get("history", run.state)
        for key in ("base_sha", "mode", "model", "harness", "verification", "check_status"):
            if key in history:
                setattr(item, key, history[key])
        patch = run.state.get("patch")
        if (
            allow_patch
            and patch
            and run.finished_at
            and as_utc(run.finished_at) + PATCH_TTL > datetime.now(UTC)
            and patch.startswith(ENCRYPTED_PREFIX)
        ):
            item.patch = self._secrets.decrypt(patch)
        return item

    async def history(self, user: AuthenticatedUser, issue_id: int) -> AutoFixHistoryOut:
        async with self._database.session() as session:
            row = await IssueAccess(session).require(user, issue_id)
            organization = await OrganizationAccess(session).require(user, str(row.organization_id))
            repository = AutoFixRepository(session)
            project = await repository.project(row.issue.project_id)
            config = await repository.config(row.issue.project_id)
            mode = self._view(project, config).mode if project else "disabled"
            runs = await repository.history(issue_id)
            can_start = (
                mode != "disabled"
                and row.issue.status == "unresolved"
                and organization.role in ("owner", "manager")
                and bool({"*", "event:write", "event:admin"}.intersection(user.scopes))
                and not any(run.status in ("queued", "running") for run in runs)
            )
            allow_patch = (
                mode != "disabled"
                and organization.role in ("owner", "manager")
                and bool(
                    {"*", "project:read", "project:write", "project:admin"}.intersection(
                        user.scopes
                    )
                )
            )
            return AutoFixHistoryOut(
                items=[
                    self._history_item(
                        run,
                        allow_patch=bool(
                            allow_patch and config and config.version == run.config_version
                        ),
                    )
                    for run in runs
                ],
                mode=mode,
                can_start=can_start,
            )

    async def start(self, user: AuthenticatedUser, issue_id: int) -> AutoFixRunOut:
        async with self._database.transaction() as session:
            row = await IssueAccess(session).require(user, issue_id, write=True)
            repository = AutoFixRepository(session)
            # manual acquires the project lock. Invalid consent rolls back the enqueue.
            run = await repository.manual(issue_id, row.issue.project_id)
            project = await repository.project(row.issue.project_id)
            config = await repository.config(row.issue.project_id)
            if not project or self._view(project, config).mode == "disabled":
                raise DomainError(409, "autofix_disabled", "AutoFix is not enabled")
            if run is None:
                raise DomainError(409, "autofix_unavailable", "Issue is not eligible for AutoFix")
            return AutoFixRunOut.model_validate(run)
