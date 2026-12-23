import base64
import json
from dataclasses import replace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from erivo.domains.autofix.github import (
    TEST,
    GitHubApp,
    GitHubError,
    Snapshot,
    _paths,
    patch_diff,
    validate_changes,
)
from erivo.domains.projects.models import Project

REPO = "org/backend"
BRANCH = "erivo/fix-42-5"
BASE, RELEASE, HEAD, TREE, PATCH, ANNOTATION, OLD, NEW = (char * 40 for char in "abcdef01")
FILE = "src/billing.py"
CHANGES = {FILE: "value = 2\n", TEST: "def test_value():\n    assert True\n"}
SNAPSHOT = Snapshot(REPO, "main", BASE, RELEASE, {FILE: "value = 1\n"}, {FILE: "value = 0\n"})


@pytest.fixture(scope="module")
def key():
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


@pytest.fixture
def project():
    repository = {"provider": "github", "url": f"https://github.com/{REPO}", "branch": "main"}
    return Project(id=12, settings={"repository": repository})


class GitHub:
    def __init__(self, key):
        self.public = serialization.load_pem_private_key(key.encode(), password=None).public_key()
        self.repo_id = 4
        self.base = BASE
        self.mode = "100644"
        self.extra = []
        self.branch = None
        self.pulls = []
        self.posts = []
        self.tree = PATCH
        self.expected_paths = {FILE, "tests/test_erivo_regression_5.py"}
        self.write = False
        self.fail_first_pull = False
        self.allow_write = True

    def handle(self, request):
        assert request.url.host == "api.github.com"
        assert "cookie" not in request.headers
        auth = request.headers["authorization"].removeprefix("Bearer ")
        if request.url.path == "/app/installations/3/access_tokens":
            jwt.decode(auth, self.public, algorithms=["RS256"], issuer="1")
            body = json.loads(request.content)
            assert body["repository_ids"] == [4]
            self.write = body["permissions"]["contents"] == "write"
            assert self.allow_write or not self.write
            expected = (
                {"contents": "write", "pull_requests": "write"}
                if self.write
                else {"contents": "read"}
            )
            assert body["permissions"] == expected
            return httpx.Response(201, json={"token": "scoped"})
        assert auth == "scoped"
        path = request.url.path.removeprefix(f"/repos/{REPO}")
        if request.method == "POST":
            assert self.write
            self.posts.append(path)
            if path == "/pulls" and self.fail_first_pull:
                assert self.branch == HEAD
                self.fail_first_pull = False
                return httpx.Response(503)
            return httpx.Response(201, json=self.create(path, json.loads(request.content)))
        assert request.method == "GET"
        if path == f"/git/ref/heads/{BRANCH}" and not self.branch:
            return httpx.Response(404)
        if path == "/pulls":
            assert request.url.params["state"] == "all"
            assert request.url.params["head"] == f"org:{BRANCH}"
        return httpx.Response(200, json=self.read(path))

    def read(self, path):
        if path in (f"/git/trees/{TREE}", f"/git/trees/{RELEASE}"):
            blob = OLD if path.endswith(RELEASE) else NEW
            file = {"path": FILE, "type": "blob", "mode": self.mode, "sha": blob}
            return {"truncated": False, "tree": [file, *self.extra]}
        if path.startswith("/git/blobs/"):
            assert path.endswith((OLD, NEW))
            value = int(path.endswith(NEW))
            content = base64.b64encode(f"value = {value}\n".encode()).decode()
            return {"encoding": "base64", "content": content + "\n"}
        return {
            "": {"id": self.repo_id, "full_name": REPO},
            "/git/ref/heads/main": {"object": {"sha": self.base}},
            "/git/ref/tags/v1": {"object": {"sha": ANNOTATION, "type": "tag"}},
            f"/git/tags/{ANNOTATION}": {"object": {"sha": RELEASE, "type": "commit"}},
            f"/git/commits/{BASE}": {"tree": {"sha": TREE}},
            f"/git/commits/{RELEASE}": {"tree": {"sha": RELEASE}},
            f"/git/ref/heads/{BRANCH}": {"object": {"sha": self.branch}},
            f"/git/commits/{HEAD}": {"tree": {"sha": self.tree}, "parents": [{"sha": BASE}]},
            "/pulls": self.pulls,
        }[path]

    def create(self, path, body):
        if path == "/git/trees":
            assert body["base_tree"] == TREE
            assert {node["path"] for node in body["tree"]} == self.expected_paths
            return {"sha": PATCH}
        if path == "/git/commits":
            assert body["parents"] == [BASE] and body["tree"] == PATCH
            return {"sha": HEAD}
        if path == "/git/refs":
            assert body == {"ref": f"refs/heads/{BRANCH}", "sha": HEAD}
            self.branch = HEAD
            return {"object": {"sha": HEAD}}
        assert path == "/pulls"
        assert body["draft"] and body["head"] == BRANCH and body["base"] == "main"
        pull = {"number": 9, "base": {"ref": "main"}, "body": body["body"]}
        self.pulls.append(pull)
        return pull


@pytest.fixture
async def app(key):
    github = GitHub(key)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(github.handle),
        cookies={"unrelated": "data"},
    ) as client:
        yield GitHubApp(client, 1, key, {12: (3, 4)}), github


async def test_read_annotated_release_and_publish_once(app, project):
    service, github = app
    snapshot = await service.snapshot(project, "refs/tags/v1", ["/root/src/billing.py"])
    assert snapshot == SNAPSHOT
    assert not github.write
    url = await service.publish(project, snapshot, CHANGES, 5, 42)
    assert url == "https://github.com/org/backend/pull/9"
    assert github.posts == ["/git/trees", "/git/commits", "/git/refs", "/pulls"]
    github.pulls[0]["state"] = "closed"
    github.base = HEAD
    assert await service.publish(project, snapshot, CHANGES, 5, 42) == url
    assert len(github.posts) == 4


async def test_resume_branch_only_when_tree_matches(app, project):
    service, github = app
    github.branch = HEAD
    github.tree = TREE
    with pytest.raises(GitHubError, match="branch_conflict"):
        await service.publish(project, SNAPSHOT, CHANGES, 5, 42)
    github.tree = PATCH
    await service.publish(project, SNAPSHOT, CHANGES, 5, 42)
    assert github.posts == ["/git/trees", "/git/trees", "/pulls"]


async def test_reject_unsafe_or_ambiguous_snapshot(app, project):
    service, github = app
    github.repo_id = 99
    with pytest.raises(GitHubError, match="repository_mismatch"):
        await service.snapshot(project, RELEASE, [FILE])
    github.repo_id = 4
    github.mode = "120000"
    with pytest.raises(GitHubError, match="forbidden_path"):
        await service.snapshot(project, RELEASE, [FILE])
    github.extra = [{"path": "other/billing.py"}]
    with pytest.raises(GitHubError, match="ambiguous_frame"):
        await service.snapshot(project, RELEASE, ["billing.py"])
    with pytest.raises(GitHubError, match="invalid_ref"):
        await service.snapshot(project, "../../main", [FILE])
    assert not github.posts


async def test_recheck_base_and_paths_before_write(app, project):
    service, github = app
    github.base = HEAD
    with pytest.raises(GitHubError, match="base_changed"):
        await service.publish(project, SNAPSHOT, CHANGES, 5, 42)
    github.base = BASE
    github.extra = [{"path": "tests", "type": "blob", "mode": "120000"}]
    with pytest.raises(GitHubError, match="test_conflict"):
        await service.publish(project, SNAPSHOT, CHANGES, 5, 42)
    assert not github.posts


@pytest.mark.parametrize(
    "path", ["../src/app.py", ".github/app.py", "deploy/release.py", "config.py", "setup.py"]
)
def test_reject_disallowed_paths_even_if_snapshot_contains_them(path):
    with pytest.raises(GitHubError, match="forbidden_path"):
        validate_changes(replace(SNAPSHOT, files={path: "x"}), {path: "new", TEST: "test"})


@pytest.mark.parametrize(
    "change",
    [
        {FILE: "ok"},
        {TEST: "ok"},
        {**CHANGES, FILE: "x\n" * 201},
        {**CHANGES, FILE: "x" * 65537},
        {**CHANGES, FILE: ""},
        {**CHANGES, FILE: "bad\x00"},
        {**CHANGES, "new.py": "y"},
    ],
)
def test_patch_policy(change):
    with pytest.raises(GitHubError):
        validate_changes(SNAPSHOT, change)


@pytest.mark.parametrize(
    "status, retryable", [(301, False), (401, False), (503, True), (429, True)]
)
async def test_reject_redirect_and_hide_credentials(status, retryable, key, project):
    def response(request):
        assert request.url.host == "api.github.com"
        return httpx.Response(status, headers={"location": "https://example.com"}, text="secret")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(response), follow_redirects=True
    ) as client:
        service = GitHubApp(client, 1, key, {12: (3, 4)})
        with pytest.raises(GitHubError) as caught:
            await service.snapshot(project, RELEASE, [FILE])
        assert caught.value.retryable == retryable
        assert "secret" not in str(caught.value)


@pytest.mark.parametrize("frame", [FILE, f"/root/{FILE}"])
def test_prefer_exact_or_longest_frame_over_shorter_suffix(frame):
    assert _paths({FILE: {}, "billing.py": {}}, [frame]) == [FILE]


def test_short_name_must_identify_one_source():
    with pytest.raises(GitHubError, match="ambiguous_frame"):
        _paths({FILE: {}, "other/billing.py": {}}, ["billing.py"])


async def test_suggestion_rechecks_current_base_with_read_only_token(app, project):
    service, github = app
    await service.ensure_current(project, SNAPSHOT)
    github.base = "c" * 40
    with pytest.raises(GitHubError, match="base_changed"):
        await service.ensure_current(project, SNAPSHOT)
    assert not github.write and not github.posts


async def test_static_draft_does_not_claim_regression_coverage(app, project):
    service, github = app
    github.expected_paths = {FILE}
    await service.publish(project, SNAPSHOT, {FILE: "value = 2"}, 5, 42, verified=False)
    assert "Tests were not run" in github.pulls[0]["body"]
    assert "regression" not in github.pulls[0]["body"]


def test_generic_patch_is_bound_to_source_and_retains_final_newlines():
    path = "src/index.ts"
    snapshot = replace(SNAPSHOT, files={path: "const x = 1"})
    changes = {path: "const x = 2\n"}
    assert _paths({path: {}}, [path], python=False) == [path]
    validate_changes(snapshot, changes, python=False)
    assert patch_diff(snapshot, changes) == (
        "--- a/src/index.ts\n+++ b/src/index.ts\n@@ -1 +1 @@\n"
        "-const x = 1\n\\ No newline at end of file\n+const x = 2\n"
    )
    with pytest.raises(GitHubError, match="forbidden_path"):
        validate_changes(snapshot, {**changes, TEST: "test"})
    for extra in (TEST, "src/other.ts"):
        with pytest.raises(GitHubError, match="forbidden_path"):
            validate_changes(snapshot, {**changes, extra: "new"}, python=False)
    with pytest.raises(GitHubError, match="diff_budget"):
        validate_changes(snapshot, {path: "new\n" * 201}, python=False)
