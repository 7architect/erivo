import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from urllib.parse import quote, urlsplit

import httpx
import orjson
from pydantic import JsonValue

from erivo.domains.projects.models import Project
from erivo.domains.suspects.schemas import ChangeRequest

_SHA = re.compile(r"[0-9a-f]{40}")
_SEGMENT = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_REF = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
MAX_HISTORY = 12
MAX_BODY = 2 * 1024 * 1024
MAX_CODEOWNERS = 128 * 1024


@dataclass(frozen=True, slots=True)
class Repository:
    provider: str
    path: str
    branch: str

    @property
    def web(self) -> str:
        return f"https://{self.provider}.com/{self.path}"

    @property
    def api(self) -> str:
        if self.provider == "github":
            return f"https://api.github.com/repos/{self.path}"
        return f"https://gitlab.com/api/v4/projects/{quote(self.path, safe='')}"


def configured_repository(project: Project) -> Repository | None:
    settings: JsonValue = project.settings.get("repository")
    if not isinstance(settings, dict):
        return None
    provider, url = settings.get("provider"), settings.get("url")
    branch = settings.get("branch") or "main"
    if not isinstance(provider, str) or not isinstance(url, str) or not isinstance(branch, str):
        return None
    provider = provider.lower()
    if provider not in ("github", "gitlab") or not _valid_ref(branch):
        return None
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.netloc.lower() != f"{provider}.com":
        return None
    if parsed.query or parsed.fragment:
        return None
    path = parsed.path.strip("/").removesuffix(".git")
    parts = path.split("/")
    if not _valid_namespace(provider, parts):
        return None
    return Repository(provider, path, branch)


def _valid_ref(ref: str) -> bool:
    return len(ref) <= 200 and bool(_REF.fullmatch(ref)) and ".." not in ref and ref != "."


def _valid_namespace(provider: str, parts: list[str]) -> bool:
    return 2 <= len(parts) <= (2 if provider == "github" else 10) and all(
        _SEGMENT.fullmatch(part) and part not in (".", "..", "-") for part in parts
    )


class ProviderError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Commit:
    sha: str
    author: str | None
    login: str | None
    message: str | None
    date: str | None


@dataclass(frozen=True, slots=True)
class ChangedFile:
    path: str
    old_path: str | None
    patch: str | None


class Provider:
    def __init__(self, client: httpx.AsyncClient, repository: Repository) -> None:
        self._client = client
        self.repository = repository
        self.github = repository.provider == "github"

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        raw: bool = False,
        missing_ok: bool = False,
    ) -> Any:
        accept = "application/json"
        if raw:
            accept = "application/vnd.github.raw+json" if self.github else "text/plain"
        # Bypass client defaults (auth, cookies, headers). Never follow provider redirects.
        request = httpx.Request(
            "GET",
            self.repository.api + path,
            params=params,
            headers={"Accept": accept, "Accept-Encoding": "identity", "User-Agent": "Erivo"},
        )
        try:
            response = await self._client.send(
                request, auth=None, follow_redirects=False, stream=True
            )
            try:
                if response.status_code == 404 and missing_ok:
                    return None
                response.raise_for_status()
                return await _read_response(response, raw)
            finally:
                await response.aclose()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError from exc

    async def history(self, ref: str, until: datetime | None) -> list[Commit]:
        params: dict[str, str | int] = {"per_page": MAX_HISTORY}
        params["sha" if self.github else "ref_name"] = ref
        if until:
            params["until"] = until.isoformat()
        path = "/commits" if self.github else "/repository/commits"
        payload = await self._get(path, params=params)
        commits = [_commit(item, self.github) for item in _rows(payload)[:MAX_HISTORY]]
        return [commit for commit in commits if commit is not None]

    async def tags(self) -> dict[str, str]:
        path = "/tags" if self.github else "/repository/tags"
        payload = await self._get(path, params={"per_page": 60})
        tags: dict[str, str] = {}
        for item in _rows(payload)[:60]:
            name = _text(item.get("name"), 256)
            sha = _sha(_obj(item.get("commit")).get("sha" if self.github else "id"))
            if name and sha:
                tags[name] = sha
        return tags

    async def changes(self, sha: str) -> tuple[list[ChangedFile], bool]:
        if self.github:
            payload = _obj(await self._get(f"/commits/{sha}", params={"per_page": 100}))
            rows = _rows(payload.get("files"))
        else:
            rows = _rows(
                await self._get(f"/repository/commits/{sha}/diff", params={"per_page": 100})
            )
        files = [self._file(item) for item in rows[:100]]
        partial = len(rows) >= 100 or any(
            item.get("too_large") or item.get("collapsed") for item in rows
        )
        return [file for file in files if file is not None], partial

    def _file(self, item: dict[str, Any]) -> ChangedFile | None:
        if item.get("status") == "removed" or item.get("deleted_file") is True:
            return None
        path = _text(item.get("filename" if self.github else "new_path"), 512)
        old = _text(item.get("previous_filename" if self.github else "old_path"), 512)
        patch = _text(item.get("patch" if self.github else "diff"), MAX_BODY)
        return ChangedFile(path, old if old != path else None, patch) if path else None

    async def change_request(self, sha: str) -> ChangeRequest | None:
        path = (
            f"/commits/{sha}/pulls" if self.github else f"/repository/commits/{sha}/merge_requests"
        )
        payload = await self._get(path, params={"per_page": 5}, missing_ok=True)
        prefix = "/pull/" if self.github else "/-/merge_requests/"
        for item in _rows(payload)[:5] if payload is not None else []:
            number = item.get("number" if self.github else "iid")
            if type(number) is not int or not 1 <= number <= 2**31 - 1:
                continue
            url = f"{self.repository.web}{prefix}{number}"
            if str(item.get("html_url" if self.github else "web_url")).lower() == url.lower():
                return ChangeRequest(number=number, title=_text(item.get("title"), 300), url=url)
        return None

    async def codeowners(self) -> tuple[str, str] | None:
        paths = (
            (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
            if self.github
            else ("CODEOWNERS", ".gitlab/CODEOWNERS", "docs/CODEOWNERS")
        )
        for name in paths:
            if self.github:
                path = f"/contents/{name}"
            else:
                path = f"/repository/files/{quote(name, safe='')}/raw"
            content = await self._get(
                path, params={"ref": self.repository.branch}, raw=True, missing_ok=True
            )
            if content is not None:
                return name, cast(str, content)
        return None


async def _read_response(response: httpx.Response, raw: bool) -> Any:
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ProviderError
    buffer = bytearray()
    limit = MAX_CODEOWNERS if raw else MAX_BODY
    async for chunk in response.aiter_bytes(chunk_size=65536):
        if len(buffer) + len(chunk) > limit:
            raise ProviderError
        buffer.extend(chunk)
    return buffer.decode("utf-8-sig") if raw else orjson.loads(buffer)


def _obj(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProviderError
    return cast(dict[str, Any], value)


def _rows(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ProviderError
    return [cast(dict[str, Any], row) for row in cast(list[object], value) if isinstance(row, dict)]


def _sha(value: object) -> str | None:
    return value if isinstance(value, str) and _SHA.fullmatch(value) else None


def _text(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _commit(item: dict[str, Any], github: bool) -> Commit | None:
    sha = _sha(item.get("sha" if github else "id"))
    if not sha:
        return None
    if github:
        data = _obj(item.get("commit"))
        author = _obj(data.get("author") or {})
        login = _obj(item.get("author") or {})
        message = _text(data.get("message"), 500)
        date = _obj(data.get("committer") or author).get("date")
        return Commit(
            sha,
            _text(author.get("name"), 200),
            _text(login.get("login"), 100),
            message.partition("\n")[0] if message else None,
            _text(date, 64),
        )
    return Commit(
        sha,
        _text(item.get("author_name"), 200),
        None,
        _text(item.get("title"), 500),
        _text(item.get("committed_date"), 64),
    )
