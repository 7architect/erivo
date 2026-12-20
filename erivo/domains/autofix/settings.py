import hashlib
from dataclasses import dataclass, field
from typing import Literal

import orjson

from erivo.api.errors import DomainError
from erivo.core.crypto import ENCRYPTED_PREFIX, SecretBox
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.audit.models import AuditEvent, AuditField
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.autofix.models import AutoFixConfig
from erivo.domains.autofix.repository import AutoFixRepository
from erivo.domains.autofix.schemas import (
    AutoFixHistoryOut,
    AutoFixProvider,
    AutoFixRunOut,
    AutoFixSettingsIn,
    AutoFixSettingsOut,
)
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.suspects.provider import configured_repository


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    project_id: int
    version: int
    mode: Literal["analyze", "draft_pr"]
    provider: AutoFixProvider
    model: str
    profile: str
    installation_id: int
    repository_id: int
    repository: str
    branch: str
    api_key: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Binding:
    installation_id: int
    repository_id: int
    repository: str
    branch: str

    def fingerprint(self, project: Project, profile: dict[str, str] | None) -> str:
        data = [self, project.settings.get("scrub"), profile]
        return hashlib.sha256(orjson.dumps(data, option=orjson.OPT_SORT_KEYS)).hexdigest()


class AutoFixSettingsService:
    def __init__(self, database: Database, secrets: SecretBox, settings: Settings) -> None:
        self._database = database
        self._secrets = secrets
        self._settings = settings

    def _binding(self, project: Project) -> _Binding | None:
        ids = self._settings.AUTOFIX_GITHUB_BINDINGS.get(project.id)
        repo = configured_repository(project)
        if not ids or min(ids) < 1 or not repo or repo.provider != "github":
            return None
        return _Binding(*ids, repo.path, repo.branch)

    def _view(self, project: Project, config: AutoFixConfig | None) -> AutoFixSettingsOut:
        profiles = self._settings.AUTOFIX_PROFILES
        binding = self._binding(project)
        options = config.options if config else {}
        result = AutoFixSettingsOut(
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
        if not binding or binding.fingerprint(project, profiles.get(result.profile)) != options.get(
            "binding"
        ):
            result.consent = False
        if (
            config
            and config.mode in ("analyze", "draft_pr")
            and project.is_active
            and result.has_api_key
            and result.consent
            and result.model
            and result.profile in profiles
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
        if body.api_key is not None:
            key = body.api_key.get_secret_value()
            config.encrypted_key = self._secrets.encrypt(key) if key else None
        elif config.options.get("provider") != body.provider:
            config.encrypted_key = None
        binding = self._binding(project)
        profile = self._settings.AUTOFIX_PROFILES.get(body.profile)
        config.version += 1
        config.mode = body.mode
        config.options = {
            "provider": body.provider,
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
                "Check project, GitHub binding, profile, model, API key and consent",
            )
        return view

    async def update(
        self, user: AuthenticatedUser, org: str, project_ref: str, body: AutoFixSettingsIn
    ) -> AutoFixSettingsOut:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(user, org, project_ref, write=True)
            repository = AutoFixRepository(session)
            config = await repository.config(project.id, lock=True)
            if config is None:
                config = AutoFixConfig(project_id=project.id, version=0, options={})
                session.add(config)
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
            return AutoFixHistoryOut(
                items=[AutoFixRunOut.model_validate(run) for run in runs],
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
