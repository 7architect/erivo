from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import orjson
import pytest
import zstandard
from pydantic import ValidationError

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.models import Event
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.ingest.buffer import Entry
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Membership, Organization, Team
from erivo.domains.pipeline.normalize import normalize
from erivo.domains.pipeline.service import _matching_owners
from erivo.domains.projects.models import OwnershipRule, Project, ProjectTeam
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.releases.models import Release, ReleaseProject
from erivo.domains.suspects.provider import MAX_CODEOWNERS, Provider, ProviderError, Repository
from erivo.domains.suspects.schemas import CodeownersApply, CodeownersIn
from erivo.domains.suspects.service import SuspectsService

HEAD, LINE, BASE = "a" * 40, "b" * 40, "c" * 40


def user(user_id):
    return AuthenticatedUser(user_id, f"{user_id}@example.test", False, 1, ["*"])


@pytest.fixture
async def database(tmp_path):
    db = Database(
        Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}", VALKEY_URL="")
    )
    await db.create_schema()
    async with db.transaction() as session:
        session.add(Organization(id=1, name="Org", slug="org"))
        session.add_all(User(id=i, email=user(i).email, password_hash="unused") for i in (1, 2, 3))
        await session.flush()
        session.add_all(
            [
                Membership(organization_id=1, user_id=1, role="manager"),
                Membership(organization_id=1, user_id=2, role="member"),
                Project(
                    id=1,
                    organization_id=1,
                    name="App",
                    slug="app",
                    settings={
                        "repository": {"provider": "github", "url": "https://github.com/acme/app"},
                    },
                ),
            ]
        )
    try:
        yield db
    finally:
        await db.dispose()


async def record_issue(database, *, release=None, with_stack=True):
    now = datetime.now(UTC)
    event_id = uuid4()
    frame = {"filename": "/private/build-token/src/run.py", "lineno": 12, "in_app": True}
    event_data = {"exception": {"values": [{"stacktrace": {"frames": [frame]}}]}}
    payload = zstandard.ZstdCompressor().compress(orjson.dumps(event_data if with_stack else {}))
    async with database.transaction() as session:
        session.add(
            Issue(
                id=1,
                project_id=1,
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
        await session.flush()
        session.add(
            Event(
                event_id=event_id,
                project_id=1,
                issue_id=1,
                received_at=now,
                timestamp=now,
                release=release,
                level="error",
                platform="python",
                title="Error",
                payload=payload,
            )
        )
    return event_id


def github_commit(sha):
    return {
        "sha": sha,
        "commit": {"message": "Fix\nDetails", "author": {"name": "Alice"}},
        "author": {"login": "alice"},
    }


async def test_github_release_window_line_ranking_pr_and_cache(database):
    event_id = await record_issue(database, release="build-token")
    async with database.transaction() as session:
        now = datetime.now(UTC)
        session.add_all(
            [
                Release(
                    id=1,
                    organization_id=1,
                    version="build-token",
                    ref="refs/tags/v2",
                    date_created=now,
                ),
                Release(
                    id=2, organization_id=1, version="v1", date_created=now - timedelta(days=1)
                ),
            ]
        )
        await session.flush()
        session.add_all(ReleaseProject(release_id=i, project_id=1) for i in (1, 2))
    requests = []

    def mock(request):
        path = request.url.path.removeprefix("/repos/acme/app")
        requests.append(path)
        assert request.url.host == "api.github.com"
        assert "token" not in str(request.url)
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if path == "/tags":
            return httpx.Response(
                200,
                json=[
                    {"name": "v2", "commit": {"sha": HEAD}},
                    {"name": "v1", "commit": {"sha": BASE}},
                ],
            )
        if path == "/commits":
            assert request.url.params["sha"] == HEAD
            return httpx.Response(200, json=[github_commit(sha) for sha in (HEAD, LINE, BASE)])
        if path == f"/commits/{HEAD}":
            return httpx.Response(200, json={"files": [{"filename": "src/run.py"}]})
        if path == f"/commits/{LINE}":
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "filename": "src/run.py",
                            "patch": "@@ -10,2 +10,3 @@\n a\n-b\n+c\n+d",
                        }
                    ]
                },
            )
        if path == f"/commits/{LINE}/pulls":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 42,
                        "title": "Fix",
                        "html_url": "https://github.com/acme/app/pull/42",
                    }
                ],
            )
        assert path == f"/commits/{HEAD}/pulls"
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(mock),
        auth=("secret", "secret"),
        cookies={"credential": "secret"},
    ) as http:
        service = SuspectsService(database, http)
        with pytest.raises(DomainError) as error:
            await service.issue_suspects(user(3), 1)
        assert error.value.status == 403
        result = await service.issue_suspects(user(2), 1)
        assert result.status == "ok" and result.basis == "release" and not result.partial
        assert result.event_id == event_id
        assert [candidate.sha for candidate in result.candidates] == [LINE, HEAD]
        winner = result.candidates[0]
        assert winner.evidence[0].match == "line" and winner.author_login == "alice"
        assert winner.message == "Fix" and winner.change_request.number == 42
        assert await service.issue_suspects(user(1), 1) == result
        assert len(requests) == 6


async def test_gitlab_nested_repository_branch_fallback_and_mr(database):
    await record_issue(database, release="no-such-tag")
    async with database.transaction() as session:
        project = await session.get(Project, 1)
        project.settings = {
            "repository": {
                "provider": "gitlab",
                "url": "https://gitlab.com/group/sub/app.git",
                "branch": "release/main",
            }
        }

    def mock(request):
        assert request.url.host == "gitlab.com"
        prefix = b"/api/v4/projects/group%2Fsub%2Fapp/repository/"
        assert request.url.raw_path.startswith(prefix)
        path = request.url.path.split("/repository/")[1]
        if path == "tags":
            return httpx.Response(429)
        if path == "commits":
            assert request.url.params["ref_name"] == "release/main"
            assert "until" in request.url.params
            return httpx.Response(200, json=[{"id": LINE, "author_name": "Bob"}, {"id": HEAD}])
        if path == f"commits/{LINE}/diff":
            return httpx.Response(
                200, json=[{"new_path": "src/run.py", "diff": "@@ -10,0 +11 @@\n+one"}]
            )
        if path == f"commits/{HEAD}/diff":
            return httpx.Response(503)
        assert path == f"commits/{LINE}/merge_requests"
        return httpx.Response(
            200,
            json=[
                {
                    "iid": 7,
                    "title": "Fix",
                    "web_url": "https://gitlab.com/group/sub/app/-/merge_requests/7",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as http:
        result = await SuspectsService(database, http).issue_suspects(user(2), 1)
    assert result.status == "ok" and result.basis == "branch" and result.partial
    (winner,) = result.candidates
    assert winner.author == "Bob" and winner.evidence[0].match == "near_line"
    assert winner.change_request.number == 7


async def test_missing_stack_does_not_contact_provider(database):
    await record_issue(database, with_stack=False)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))
    ) as http:
        result = await SuspectsService(database, http).issue_suspects(user(2), 1)
    assert result.status == "no_stack"


async def test_codeowners_preview_and_explicit_replacement_preserve_manual_rules(database):
    content = "* @team\n/src/**/r?n.py @member\n/src/run.py @member @team\n"
    async with database.transaction() as session:
        session.add(
            OwnershipRule(project_id=1, matcher="path", pattern="manual*", assignee_user_id=1)
        )
        session.add(Team(id=2, organization_id=1, slug="app-team", name="App Team"))
        await session.flush()
        session.add(ProjectTeam(project_id=1, team_id=2))

    def mock(request):
        assert request.url.params["ref"] == "main"
        assert request.url.path == "/repos/acme/app/contents/.github/CODEOWNERS"
        return httpx.Response(200, text=content)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as http:
        service = SuspectsService(database, http)
        mapping = CodeownersIn(owners={"@team": "team:2", "@member": 2})
        with pytest.raises(DomainError) as error:
            await service.preview_codeowners(user(2), "org", "app", mapping)
        assert error.value.status == 403
        preview = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert preview.revision is None
        assert [warning.code for warning in preview.warnings] == ["ambiguous_owner"]
        content = "* @team\n/src/**/r?n.py @member\n"
        preview = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert [
            (rule.pattern, rule.assignee_user_id, rule.assignee_team_id) for rule in preview.rules
        ] == [("*", None, 2), ("/src/**/r?n.py", 2, None)]
        async with database.session() as session:
            assert [rule.pattern for rule in await OwnershipRepository(session).list_rules(1)] == [
                "manual*"
            ]
        apply = CodeownersApply(owners=mapping.owners, revision=preview.revision)
        content += "# upstream changed\n"
        with pytest.raises(DomainError) as error:
            await service.apply_codeowners(user(1), "org", "app", apply)
        assert error.value.status == 409
        preview = await service.preview_codeowners(user(1), "org", "app", mapping)
        apply = CodeownersApply(owners=mapping.owners, revision=preview.revision)
        first = await service.apply_codeowners(user(1), "org", "app", apply)
        with pytest.raises(DomainError) as error:
            await service.apply_codeowners(user(1), "org", "app", apply)
        assert error.value.status == 409
        async with database.session() as session:
            active = await OwnershipRepository(session).list_rules(1, active=True)
        for path, expected in (
            ("src/run.py", [first.rule_ids[1]]),
            ("src/pkg/run.py", [first.rule_ids[1]]),
            ("pkg/src/run.py", [first.rule_ids[0]]),
            ("manual.py", [active[0].id, first.rule_ids[0]]),
        ):
            payload = orjson.dumps(
                {"exception": {"values": [{"stacktrace": {"frames": [{"filename": path}]}}]}}
            )
            event = normalize(Entry(1, "event", uuid4().hex, 0, "", payload))
            assert [rule.id for rule in _matching_owners(event, active)] == expected
        same = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert same.disable_rule_ids == []
        assert (
            await service.apply_codeowners(
                user(1),
                "org",
                "app",
                CodeownersApply(
                    owners=mapping.owners,
                    revision=same.revision,
                ),
            )
            == first
        )
        content = "* @team\n/docs/ @team\n"
        preview = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert preview.disable_rule_ids == first.rule_ids[1:]
        applied = await service.apply_codeowners(
            user(1), "org", "app", CodeownersApply(owners=mapping.owners, revision=preview.revision)
        )
        assert applied.rule_ids[0] == first.rule_ids[0]
        assert applied.disabled_rule_ids == first.rule_ids[1:]

        content = ""
        empty = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert empty.disable_rule_ids == applied.rule_ids
        cleared = await service.apply_codeowners(
            user(1), "org", "app", CodeownersApply(owners=mapping.owners, revision=empty.revision)
        )
        assert cleared.rule_ids == []
        assert cleared.disabled_rule_ids == applied.rule_ids
    async with database.session() as session:
        active = await OwnershipRepository(session).list_rules(1, active=True)
        assert [(rule.pattern, rule.assignee_user_id) for rule in active] == [("manual*", 1)]


async def test_codeowners_warnings_and_rechecks_assignee_on_apply(database):
    content = "* @team"
    async with database.transaction() as session:
        session.add(Team(id=1, organization_id=1, slug="team", name="Team"))
        await session.flush()
        session.add(ProjectTeam(project_id=1, team_id=1))

    def mock(request):
        return httpx.Response(200, text=content)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as http:
        service = SuspectsService(database, http)
        mapping = CodeownersIn(owners={"@team": "team:1", "@outsider": 3})
        preview = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert preview.revision is not None
        async with database.transaction() as session:
            link = await session.get(ProjectTeam, (1, 1))
            await session.delete(link)
        with pytest.raises(DomainError) as error:
            await service.apply_codeowners(
                user(1),
                "org",
                "app",
                CodeownersApply(owners=mapping.owners, revision=preview.revision),
            )
        assert error.value.status == 422
        content = "* @team\n*.py @outsider\n[Section]\n/foo/[ab] @team\n/f?o @unknown\n"
        preview = await service.preview_codeowners(user(1), "org", "app", mapping)
        assert preview.revision is None
        assert [(warning.line, warning.code) for warning in preview.warnings] == [
            (1, "invalid_member"),
            (2, "invalid_member"),
            (3, "unsupported_pattern"),
            (4, "unsupported_pattern"),
            (5, "unmapped_owner"),
        ]


@pytest.mark.parametrize("target", ["team:0", "team:9223372036854775808", "2", True])
def test_codeowners_rejects_invalid_mapping_values(target):
    with pytest.raises(ValidationError):
        CodeownersIn.model_validate({"owners": {"@target": target}})


@pytest.mark.parametrize("upstream", [302, 200])
async def test_provider_rejects_redirects_and_oversize_codeowners(upstream):
    def mock(request):
        assert request.url.host == "api.github.com"
        return httpx.Response(
            upstream,
            headers={"location": "https://other.invalid/"},
            content=b"x" * (MAX_CODEOWNERS + 1),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(mock), follow_redirects=True
    ) as http:
        with pytest.raises(ProviderError):
            await Provider(http, Repository("github", "acme/app", "main")).codeowners()


async def test_gitlab_codeowners_falls_back_to_gitlab_directory():
    seen = []

    def mock(request):
        assert request.headers["accept"] == "text/plain"
        seen.append(request.url.raw_path)
        if len(seen) == 1:
            assert b"/files/CODEOWNERS/raw?ref=dev" in seen[0]
            return httpx.Response(404)
        assert b"/files/.gitlab%2FCODEOWNERS/raw?ref=dev" in seen[1]
        return httpx.Response(200, text="/src/ @devs")

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as http:
        provider = Provider(http, Repository("gitlab", "group/sub/app", "dev"))
        assert await provider.codeowners() == (".gitlab/CODEOWNERS", "/src/ @devs")


async def test_untrusted_repository_origin_is_not_requested(database):
    await record_issue(database)
    async with database.transaction() as session:
        project = await session.get(Project, 1)
        project.settings = {
            "repository": {"provider": "github", "url": "https://github.com@other.invalid/acme/app"}
        }
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))
    ) as http:
        service = SuspectsService(database, http)
        assert (await service.issue_suspects(user(2), 1)).status == "unconfigured"
