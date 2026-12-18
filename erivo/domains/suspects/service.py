import asyncio
import time
from collections import OrderedDict
from datetime import UTC, datetime
from hmac import compare_digest

import httpx

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.events.models import Event
from erivo.domains.events.repository import EventRepository
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.projects.schemas import OwnershipIn
from erivo.domains.releases.models import Release
from erivo.domains.suspects.codeowners import build_preview
from erivo.domains.suspects.provider import (
    MAX_HISTORY,
    Commit,
    Provider,
    ProviderError,
    configured_repository,
)
from erivo.domains.suspects.ranking import Frame, rank_commit, stack_frames
from erivo.domains.suspects.repository import CODEOWNERS_SOURCE, SuspectsRepository
from erivo.domains.suspects.schemas import (
    CodeownersApplied,
    CodeownersApply,
    CodeownersIn,
    CodeownersPreview,
    Suspect,
    SuspectsOut,
)


class SuspectsService:
    def __init__(self, database: Database, client: httpx.AsyncClient) -> None:
        self._database = database
        self._client = client
        self._slots = asyncio.Semaphore(4)
        self._cache: OrderedDict[tuple[object, ...], tuple[float, SuspectsOut]] = OrderedDict()

    async def issue_suspects(self, user: AuthenticatedUser, issue_id: int) -> SuspectsOut:
        async with self._database.session() as session:
            issue = (await IssueAccess(session).require(user, issue_id)).issue
            project = await SuspectsRepository(session).project(issue.project_id)
            if project is None:
                raise not_found()
            config = configured_repository(project)
            if config is None:
                return SuspectsOut(status="unconfigured")
            events = await EventRepository(session).list_for_issue(issue.id, limit=3)
        for event in events:
            frames = await asyncio.to_thread(stack_frames, event.payload)
            if frames:
                return await self._analyse_event(
                    issue_id, Provider(self._client, config), event, frames
                )
        return SuspectsOut(status="no_stack")

    async def _analyse_event(
        self, issue_id: int, provider: Provider, event: Event, frames: list[Frame]
    ) -> SuspectsOut:
        current, previous = None, None
        if event.release:
            async with self._database.session() as session:
                current, previous = await SuspectsRepository(session).releases(
                    event.project_id, event.release
                )
        current_refs = _release_refs(current, event.release)
        previous_refs = _release_refs(previous)
        key = (
            issue_id,
            event.event_id,
            event.received_at,
            provider.repository,
            current_refs,
            previous_refs,
        )
        if (cached := self._cache.get(key)) and cached[0] > time.monotonic():
            self._cache.move_to_end(key)
            return cached[1]
        if self._slots.locked():
            return SuspectsOut(status="unavailable", event_id=event.event_id, release=event.release)
        async with self._slots:
            result = await _find_suspects(provider, event, frames, current_refs, previous_refs)
        ttl = 180 if result.status == "ok" else 20
        self._cache[key] = (time.monotonic() + ttl, result)
        self._cache.move_to_end(key)
        if len(self._cache) > 256:
            self._cache.popitem(last=False)
        return result

    async def preview_codeowners(
        self, user: AuthenticatedUser, org: str, project_ref: str, body: CodeownersIn
    ) -> CodeownersPreview:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, org, project_ref, write=True)
        provider, name, content = await self._load_codeowners(project)
        async with self._database.session() as session:
            current = await ProjectAccess(session).require(user, org, project_ref, write=True)
            if current.id != project.id or configured_repository(current) != provider.repository:
                raise _stale_preview()
            return await build_preview(
                session, current.id, provider.repository, name, content, body.owners
            )

    async def apply_codeowners(
        self, user: AuthenticatedUser, org: str, project_ref: str, body: CodeownersApply
    ) -> CodeownersApplied:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, org, project_ref, write=True)
        provider, name, content = await self._load_codeowners(project)
        async with self._database.transaction() as session:
            locked = (await ProjectRepository(session).lock_many([project.id])).get(project.id)
            if locked is None or configured_repository(locked) != provider.repository:
                raise _stale_preview()
            authorized = await ProjectAccess(session).require(user, org, project_ref, write=True)
            if authorized.id != locked.id:
                raise _stale_preview()
            preview = await build_preview(
                session, locked.id, provider.repository, name, content, body.owners, lock=True
            )
            if preview.revision is None:
                raise DomainError(422, "codeowners_unresolved", "Resolve CODEOWNERS warnings first")
            if not compare_digest(preview.revision, body.revision):
                raise _stale_preview()
            rules = [
                OwnershipIn(
                    matcher="path",
                    pattern=rule.pattern,
                    assignee_user_id=rule.assignee_user_id,
                    assignee_team_id=rule.assignee_team_id,
                )
                for rule in preview.rules
            ]
            applied = await OwnershipRepository(session).sync_codeowners(
                locked.id, CODEOWNERS_SOURCE, rules
            )
            return CodeownersApplied(
                rule_ids=[rule.id for rule in applied], disabled_rule_ids=preview.disable_rule_ids
            )

    async def _load_codeowners(self, project: Project) -> tuple[Provider, str, str]:
        config = configured_repository(project)
        if config is None:
            raise DomainError(
                422, "repository_unconfigured", "Configure a supported repository first"
            )
        provider = Provider(self._client, config)
        if self._slots.locked():
            raise DomainError(503, "repository_busy", "Repository lookup is busy")
        try:
            async with self._slots, asyncio.timeout(6):
                result = await provider.codeowners()
        except (ProviderError, TimeoutError) as exc:
            raise DomainError(503, "repository_unavailable", "Could not read repository") from exc
        if result is None:
            raise DomainError(404, "codeowners_not_found", "CODEOWNERS was not found")
        return provider, *result


def _stale_preview() -> DomainError:
    return DomainError(409, "codeowners_stale", "CODEOWNERS preview changed; preview again")


def _release_refs(release: Release | None, fallback: str | None = None) -> tuple[str, ...]:
    values = (release.ref, release.version) if release is not None else (fallback,)
    return tuple(value for value in values if value)


def _resolve(refs: tuple[str, ...], tags: dict[str, str], shas: set[str]) -> str | None:
    for ref in refs:
        tag = ref.removeprefix("refs/tags/")
        if tag in tags:
            return tags[tag]
        sha = ref.lower()
        if sha in shas:
            return sha
    return None


async def _find_suspects(
    provider: Provider,
    event: Event,
    frames: list[Frame],
    current_refs: tuple[str, ...],
    previous_refs: tuple[str, ...],
) -> SuspectsOut:
    result = SuspectsOut(
        status="ok", event_id=event.event_id, release=event.release, basis="branch"
    )
    candidates: list[Suspect] = []
    try:
        async with asyncio.timeout(8):
            await _collect_candidates(
                provider, event.timestamp, frames, current_refs, previous_refs, result, candidates
            )
            candidates.sort(key=lambda item: -item.score)  # Stable: newest first on ties.
            for candidate in candidates[:3]:
                try:
                    candidate.change_request = await provider.change_request(candidate.sha)
                except ProviderError:
                    result.partial = True
    except (ProviderError, TimeoutError):
        result.partial = True
        if not candidates:
            result.status = "unavailable"
    candidates.sort(key=lambda item: -item.score)
    result.candidates = candidates[:5]
    return result


async def _collect_candidates(
    provider: Provider,
    timestamp: datetime,
    frames: list[Frame],
    current_refs: tuple[str, ...],
    previous_refs: tuple[str, ...],
    result: SuspectsOut,
    candidates: list[Suspect],
) -> None:
    history = await _release_history(provider, timestamp, current_refs, previous_refs, result)
    diff_count = 0
    for commit in history:
        try:
            files, partial = await provider.changes(commit.sha)
        except ProviderError:
            result.partial = True
            continue
        diff_count += 1
        result.partial |= partial
        if candidate := await asyncio.to_thread(
            rank_commit, provider.repository, commit, files, frames
        ):
            candidates.append(candidate)
    if history and not diff_count:
        result.status = "unavailable"


async def _release_history(
    provider: Provider,
    timestamp: datetime,
    current_refs: tuple[str, ...],
    previous_refs: tuple[str, ...],
    result: SuspectsOut,
) -> list[Commit]:
    tags: dict[str, str] = {}
    if current_refs:
        try:
            tags = await provider.tags()
        except ProviderError:
            result.partial = True
    head = _resolve(current_refs, tags, set())
    until = timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)
    if head:
        try:
            history = await provider.history(head, None)
            result.basis = "release"
        except ProviderError:
            result.partial = True
            history = await provider.history(provider.repository.branch, until)
    else:
        history = await provider.history(provider.repository.branch, until)
    shas = {commit.sha for commit in history}
    resolved = _resolve(current_refs, tags, shas)
    if resolved in shas:
        history = history[next(i for i, commit in enumerate(history) if commit.sha == resolved) :]
        result.basis = "release"
    base = _resolve(previous_refs, tags, shas) if result.basis == "release" else None
    if base in shas:
        history = history[
            : next((i for i, commit in enumerate(history) if commit.sha == base), len(history))
        ]
    elif len(history) == MAX_HISTORY:
        result.partial = True
    return history
