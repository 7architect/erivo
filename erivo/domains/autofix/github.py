"""GitHub App snapshots and publication for AutoFix."""

import asyncio
import base64
import re
from dataclasses import dataclass
from difflib import SequenceMatcher, unified_diff
from io import StringIO

import httpx

from erivo.domains.autofix.github_api import GitHubAPI, GitHubError, Object, obj, rows, sha
from erivo.domains.projects.models import Project
from erivo.domains.suspects.provider import configured_repository

TEST = "tests/test_erivo_regression.py"
MAX_BYTES = 64 * 1024
MAX_FILES = 5
MAX_LINES = 200
SOURCE_EXTENSIONS = frozenset(
    {
        "py",
        "js",
        "jsx",
        "ts",
        "tsx",
        "go",
        "java",
        "kt",
        "rs",
        "rb",
        "php",
        "cs",
        "cpp",
        "c",
        "h",
        "swift",
    }
)
EXCLUDED = frozenset(
    {
        "conftest",
        "settings",
        "config",
        "setup",
        "secrets",
        "credentials",
        "sitecustomize",
        "usercustomize",
        "migrations",
        "deploy",
        "ci",
        "scripts",
        "tests",
    }
)


@dataclass(frozen=True, slots=True)
class Snapshot:
    repo: str
    branch: str
    base_sha: str
    release_sha: str
    files: dict[str, str]
    release_files: dict[str, str]


def _source(path: str, *, python: bool) -> bool:
    stem, _, ext = path.rpartition(".")
    return (
        len(path) <= 256
        and (ext == "py" if python else ext in SOURCE_EXTENSIONS)
        and bool(re.fullmatch(r"(?:[\w-]+/)*[\w-]+", stem, re.ASCII))
        and not EXCLUDED.intersection(stem.lower().split("/"))
        and not path.rsplit("/", 1)[-1].startswith("test_")
    )


def _check_text(text: str) -> None:
    if "\x00" in text or len(text.encode()) > MAX_BYTES or text.count("\n") > 3000:
        raise GitHubError("github_invalid_source")


def validate_changes(snapshot: Snapshot, changes: dict[str, str], *, python: bool = True) -> None:
    """Only the isolated Python profile can add its prescribed regression test."""
    if not 1 <= len(changes) <= MAX_FILES or (python and (TEST not in changes or len(changes) < 2)):
        raise GitHubError("github_invalid_patch")
    count = 0
    for path, content in changes.items():
        if python and path == TEST:
            if path in snapshot.files:
                raise GitHubError("github_test_conflict")
        elif path not in snapshot.files or not _source(path, python=python):
            raise GitHubError("github_forbidden_path")
        original = snapshot.files.get(path, "")
        if not content.strip() or content == original:
            raise GitHubError("github_invalid_patch")
        _check_text(content)
        matcher = SequenceMatcher(
            None, StringIO(original).readlines(), StringIO(content).readlines()
        )
        count += sum((b - a) + (d - c) for op, a, b, c, d in matcher.get_opcodes() if op != "equal")
        if count > MAX_LINES:
            raise GitHubError("github_diff_budget")


def patch_diff(snapshot: Snapshot, changes: dict[str, str]) -> str:
    """Render a validated patch, preserving missing final newlines for git apply."""
    lines: list[str] = []
    for path, content in changes.items():
        original = snapshot.files.get(path, "")
        source = f"a/{path}" if path in snapshot.files else "/dev/null"
        for line in unified_diff(
            StringIO(original).readlines(), StringIO(content).readlines(), source, f"b/{path}"
        ):
            lines.append(line)
            if not line.endswith("\n"):
                lines.append("\n\\ No newline at end of file\n")
    return "".join(lines)


def _ref(ref: str) -> str:
    if (
        not 1 <= len(ref) <= 200
        or not re.fullmatch(r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*", ref)
        or ".." in ref
        or "." in ref.split("/")
    ):
        raise GitHubError("github_invalid_ref")
    return ref


async def _head(api: GitHubAPI, branch: str, *, missing_ok: bool = False) -> str | None:
    data = await api.get(f"/git/ref/heads/{_ref(branch)}", missing_ok=missing_ok)
    if data is None:
        return None
    return sha(obj(obj(data).get("object")).get("sha"))


async def _release(api: GitHubAPI, ref: str) -> str:
    if re.fullmatch("[a-fA-F0-9]{40}", ref):
        return ref.lower()
    tag = _ref(ref.removeprefix("refs/tags/"))
    data = obj(await api.get(f"/git/ref/tags/{tag}"))
    target = obj(data.get("object"))
    if target.get("type") == "tag":
        annotation = obj(await api.get(f"/git/tags/{sha(target.get('sha'))}"))
        target = obj(annotation.get("object"))
    if target.get("type") != "commit":
        raise GitHubError("github_invalid_tag")
    return sha(target.get("sha"))


async def _tree(api: GitHubAPI, commit_sha: str) -> tuple[str, dict[str, Object]]:
    commit = obj(await api.get(f"/git/commits/{sha(commit_sha)}"))
    tree_sha = sha(obj(commit.get("tree")).get("sha"))
    tree = obj(await api.get(f"/git/trees/{tree_sha}", params={"recursive": "1"}))
    if tree.get("truncated") is not False:
        raise GitHubError("github_incomplete_tree")
    return tree_sha, {str(item.get("path")): item for item in rows(tree.get("tree"))}


def _paths(tree: dict[str, Object], frames: list[str], *, python: bool = True) -> list[str]:
    sources = {p for p in tree if _source(p, python=python)}
    selected: list[str] = []
    for frame in frames[:12]:
        path = (
            frame
            if frame in sources
            else max((p for p in sources if frame.endswith("/" + p)), key=len, default=None)
        )
        if path is None:
            candidates = [p for p in sources if p.endswith("/" + frame)]
            if len(candidates) > 1:
                raise GitHubError("github_ambiguous_frame")
            if not candidates:
                continue
            path = candidates[0]
        if path not in selected:
            selected.append(path)
        if len(selected) == MAX_FILES:
            break
    if not selected:
        raise GitHubError("github_no_matching_frame")
    return selected


async def _source_file(api: GitHubAPI, node: Object, cache: dict[str, str]) -> str:
    if node.get("mode") != "100644" or node.get("type") != "blob":
        raise GitHubError("github_forbidden_path")
    source_sha = sha(node.get("sha"))
    if source_sha not in cache:
        blob = obj(await api.get(f"/git/blobs/{source_sha}"))
        content = blob.get("content")
        if not isinstance(content, str) or blob.get("encoding") != "base64":
            raise GitHubError("github_invalid_blob")
        try:
            text = base64.b64decode(content.replace("\n", ""), validate=True).decode()
        except ValueError:
            raise GitHubError("github_invalid_blob") from None
        _check_text(text)
        cache[source_sha] = text
    return cache[source_sha]


class GitHubApp:
    def __init__(
        self,
        client: httpx.AsyncClient,
        app_id: int,
        private_key: str,
        bindings: dict[int, tuple[int, int]],
    ) -> None:
        self._client = client
        self._app_id = app_id
        self._private_key = private_key
        self._bindings = bindings

    async def _connect(self, project: Project, *, write: bool) -> GitHubAPI:
        repo = configured_repository(project)
        binding = self._bindings.get(project.id)
        if not repo or repo.provider != "github" or not binding:
            raise GitHubError("github_unbound")
        _ref(repo.branch)
        return await GitHubAPI.connect(
            self._client, repo, binding, self._app_id, self._private_key, write=write
        )

    async def snapshot(
        self, project: Project, release_ref: str, frame_paths: list[str], *, python: bool = True
    ) -> Snapshot:
        api = await self._connect(project, write=False)
        repo = api.repo
        base = sha(await _head(api, repo.branch))
        release = await _release(api, release_ref)
        _, released = await _tree(api, release)
        paths = _paths(released, frame_paths, python=python)
        current = released if release == base else (await _tree(api, base))[1]
        cache: dict[str, str] = {}
        files: dict[str, str] = {}
        release_files: dict[str, str] = {}
        for path in paths:
            if path not in current:
                raise GitHubError("github_missing_source")
            files[path] = await _source_file(api, current[path], cache)
            release_files[path] = await _source_file(api, released[path], cache)
        return Snapshot(repo.path, repo.branch, base, release, files, release_files)

    async def _target(self, project: Project, snapshot: Snapshot, *, write: bool) -> GitHubAPI:
        api = await self._connect(project, write=write)
        if (api.repo.path, api.repo.branch) != (snapshot.repo, snapshot.branch):
            raise GitHubError("github_target_changed")
        return api

    async def ensure_current(self, project: Project, snapshot: Snapshot) -> None:
        api = await self._target(project, snapshot, write=False)
        if snapshot.base_sha != await _head(api, snapshot.branch):
            raise GitHubError("github_base_changed")

    async def publish(
        self,
        project: Project,
        snapshot: Snapshot,
        changes: dict[str, str],
        run_id: int,
        issue_id: int,
        *,
        verified: bool = True,
    ) -> str:
        await asyncio.to_thread(validate_changes, snapshot, changes, python=verified)
        api = await self._target(project, snapshot, write=True)
        branch = f"erivo/fix-{issue_id}-{run_id}"
        marker = f"<!-- erivo-autofix:{project.id}:{issue_id}:{run_id} -->"
        existing = await _previous(api, branch, marker)
        if existing is not None:
            return existing
        if snapshot.base_sha != await _head(api, snapshot.branch):
            raise GitHubError("github_base_changed")
        tree = await _build_tree(api, snapshot, changes, run_id)
        title = f"Erivo AutoFix for issue {issue_id} (run {run_id})"
        head = await _ensure_branch(api, branch, snapshot.base_sha, title, tree)
        if (
            await _head(api, branch) != head
            or await _head(api, snapshot.branch) != snapshot.base_sha
        ):
            raise GitHubError("github_target_changed")
        checks = (
            "The isolated regression check failed on the base snapshot and passed with this patch."
            if verified
            else "Static patch checks passed. Tests were not run."
        )
        body = (
            f"{marker}\n\nAutomated draft for Erivo issue {issue_id}. Review before merging.\n\n"
            f"Release `{snapshot.release_sha}` · base `{snapshot.base_sha}`.\n\n"
            f"{checks} Run the repository's full CI before merging."
        )
        data = await api.post(
            "/pulls",
            {"head": branch, "base": snapshot.branch, "title": title, "body": body, "draft": True},
        )
        return _pull_url(api, data)


def _pull_url(api: GitHubAPI, data: Object) -> str:
    number = data.get("number")
    if type(number) is not int or number < 1:
        raise GitHubError("github_invalid_response")
    return f"{api.repo.web}/pull/{number}"


async def _previous(api: GitHubAPI, branch: str, marker: str) -> str | None:
    owner = api.repo.path.split("/")[0]
    result = await api.get("/pulls", params={"head": f"{owner}:{branch}", "state": "all"})
    pulls = rows(result)
    if not pulls:
        return None
    for pull in pulls:
        if marker in str(pull.get("body")) and obj(pull.get("base")).get("ref") == api.repo.branch:
            return _pull_url(api, pull)
    raise GitHubError("github_pr_conflict")


async def _build_tree(
    api: GitHubAPI, snapshot: Snapshot, changes: dict[str, str], run_id: int
) -> str:
    tree_sha, files = await _tree(api, snapshot.base_sha)
    test = f"tests/test_erivo_regression_{run_id}.py"
    if TEST in changes and (
        test in files or ("tests" in files and files["tests"].get("type") != "tree")
    ):
        raise GitHubError("github_test_conflict")
    nodes: list[Object] = []
    for path, content in changes.items():
        if path != TEST and files.get(path, {}).get("mode") != "100644":
            raise GitHubError("github_forbidden_path")
        nodes.append(
            {
                "path": test if path == TEST else path,
                "mode": "100644",
                "type": "blob",
                "content": content,
            }
        )
    created = await api.post("/git/trees", {"base_tree": tree_sha, "tree": nodes})
    return sha(created.get("sha"))


async def _ensure_branch(api: GitHubAPI, branch: str, parent: str, title: str, tree: str) -> str:
    previous = await _head(api, branch, missing_ok=True)
    if previous:
        commit = obj(await api.get(f"/git/commits/{previous}"))
        parents = [p.get("sha") for p in rows(commit.get("parents"))]
        if obj(commit.get("tree")).get("sha") != tree or parents != [parent]:
            raise GitHubError("github_branch_conflict")
        return previous
    commit = await api.post("/git/commits", {"message": title, "tree": tree, "parents": [parent]})
    head = sha(commit.get("sha"))
    await api.post("/git/refs", {"ref": f"refs/heads/{branch}", "sha": head})
    return head
