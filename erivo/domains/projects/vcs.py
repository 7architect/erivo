import time
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import quote, urlsplit

import httpx
from pydantic import JsonValue

from erivo.domains.projects.models import Project


@dataclass(frozen=True, slots=True)
class RepositoryConfig:
    provider: str
    owner: str
    repo: str
    branch: str
    url: str


@dataclass(frozen=True, slots=True)
class CommitInfo:
    ref: str
    url: str | None = None
    author: str | None = None
    message: str | None = None
    date: str | None = None


def repository_config(project: Project) -> RepositoryConfig | None:
    repository: JsonValue = project.settings.get("repository")
    if not isinstance(repository, dict):
        return None
    provider = str(repository.get("provider") or "").lower()
    branch = str(repository.get("branch") or "main")
    if provider not in ("github", "gitlab"):
        return None
    url = str(repository.get("url") or "").strip()
    if not url:
        return None
    parts = [part for part in urlsplit(url).path.split("/") if part]
    if len(parts) < 2:
        return None
    return RepositoryConfig(
        provider=provider,
        owner=parts[0],
        repo=parts[1].removesuffix(".git"),
        branch=branch,
        url=url.rstrip("/"),
    )


class VcsService:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._cache: dict[tuple[str, str, str], tuple[float, CommitInfo]] = {}

    async def commit(self, project: Project, ref: str) -> CommitInfo:
        config = repository_config(project)
        if config is None:
            return CommitInfo(ref=ref)
        cache_key = (config.provider, f"{config.owner}/{config.repo}", ref)
        cached = self._cache.get(cache_key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            if config.provider == "github":
                info = await self._github(config, ref)
            else:
                info = await self._gitlab(config, ref)
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            info = CommitInfo(ref=ref, url=_commit_page(config, ref))
        self._cache[cache_key] = (time.monotonic() + 300, info)
        return info

    async def _github(self, config: RepositoryConfig, ref: str) -> CommitInfo:
        response = await self._client.get(
            f"https://api.github.com/repos/{config.owner}/{config.repo}/commits/{ref}",
            headers={"Accept": "application/vnd.github+json"},
        )
        response.raise_for_status()
        payload = cast(dict[str, Any], response.json())
        commit = cast(dict[str, Any], payload["commit"])
        author = cast(dict[str, Any], commit.get("author") or {})
        return CommitInfo(
            ref=str(payload.get("sha") or ref),
            url=cast(str | None, payload.get("html_url")) or _commit_page(config, ref),
            author=cast(str | None, author.get("name")),
            message=str(commit.get("message") or "").splitlines()[0] or None,
            date=cast(str | None, author.get("date")),
        )

    async def _gitlab(self, config: RepositoryConfig, ref: str) -> CommitInfo:
        project_id = quote(f"{config.owner}/{config.repo}", safe="")
        response = await self._client.get(
            f"https://gitlab.com/api/v4/projects/{project_id}/repository/commits/{ref}"
        )
        response.raise_for_status()
        payload = cast(dict[str, Any], response.json())
        return CommitInfo(
            ref=str(payload.get("id") or ref),
            url=cast(str | None, payload.get("web_url")) or _commit_page(config, ref),
            author=cast(str | None, payload.get("author_name")),
            message=str(payload.get("title") or "") or None,
            date=cast(str | None, payload.get("committed_date")),
        )


def _commit_page(config: RepositoryConfig, ref: str) -> str:
    if config.provider == "gitlab":
        return f"{config.url}/-/commit/{ref}"
    return f"{config.url}/commit/{ref}"
