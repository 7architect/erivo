from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson
import pytest
from httpx import ASGITransport, AsyncClient

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.service import IdentityService
from erivo.domains.ingest.buffer import Entry
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Membership
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.teams.models import PrivateProject
from erivo.domains.telemetry.ingest import parse_telemetry
from erivo.domains.telemetry.models import Session, SessionAggregate
from erivo.runners.api import create_app

RELEASES = "/api/0/organizations/example/releases/"
VERSION = "app/v2"
HEALTH = f"{RELEASES}{VERSION}/health/"
DEPLOYS = f"{RELEASES}{VERSION}/deploys/"
START = datetime(2026, 1, 1, tzinfo=UTC)
WINDOW = {
    "project": "app",
    "start": "2026-01-01T04:30:00+04:00",
    "end": "2026-01-01T07:00:00+04:00",
    "interval": "hour",
}


@pytest.fixture
async def release_api(tmp_path):
    app = create_app(Settings(LITE_DATA_DIR=tmp_path, SERVER_ROLE="api"))
    async with app.router.lifespan_context(app):
        database = await app.state.container.get(Database)
        await database.create_schema()
        identity = await app.state.container.get(IdentityService)
        owner = await identity.create_user("release-owner@example.com", "secure-password")
        member = await identity.create_user("release-member@example.com", "secure-password")

        async def auth(user, scopes=None):
            token = await identity.issue_token(user.id, "Release tests", scopes or ["*"])
            return {"Authorization": f"Bearer {token.token}"}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers=await auth(owner)
        ) as client:
            created = await client.post(
                "/api/0/organizations/", json={"name": "Example", "slug": "example"}
            )
            assert created.status_code == 201, created.text
            async with database.transaction() as session:
                session.add(
                    Membership(
                        organization_id=created.json()["id"], user_id=member.id, role="member"
                    )
                )
            projects = {}
            for slug in ("app", "private", "unlinked"):
                result = await client.post(
                    "/api/0/organizations/example/projects/", json={"name": slug, "slug": slug}
                )
                assert result.status_code == 201, result.text
                projects[slug] = result.json()["id"]
            async with database.transaction() as session:
                session.add(PrivateProject(project_id=projects["private"]))
            for version, linked in (
                (VERSION, ["app", "private"]),
                ("v1", ["app"]),
                ("other", ["private"]),
            ):
                result = await client.post(RELEASES, json={"version": version, "projects": linked})
                assert result.status_code == 201, result.text
            yield (
                database,
                client,
                projects,
                await auth(member),
                await auth(owner, ["project:read"]),
            )


def issue(project_id, short_id, *, version=VERSION, status="unresolved", started=START):
    return Issue(
        project_id=project_id,
        short_id=short_id,
        first_seen=started,
        last_seen=started,
        title="Example error",
        culprit="app",
        level="error",
        platform="python",
        type="error",
        meta={},
        first_release=version,
        last_release=version,
        status=status,
    )


async def test_release_health_filters_adoption_comparison_and_issues(release_api):
    db, client, projects, _, _ = release_api
    first = START + timedelta(minutes=30)
    second = START + timedelta(hours=1, minutes=5)
    third = START + timedelta(hours=2)
    async with db.transaction() as session:
        for i, (project, version, status, did, env, platform, started) in enumerate(
            [
                ("app", VERSION, "exited", "alice", "prod", "python", first),
                ("app", VERSION, "crashed", "alice", "prod", "python", second),
                ("app", VERSION, "abnormal", "bob", "prod", "python", second),
                ("app", VERSION, "crashed", "[Filtered]", "prod", "python", second),
                ("app", VERSION, "exited", None, "prod", "javascript", second),
                ("app", VERSION, "exited", None, "prod", None, second),
                ("app", VERSION, "exited", None, "prod", 17, second),
                ("app", VERSION, "exited", "staging", "staging", "python", third),
                ("app", VERSION, "crashed", "end", "prod", "python", START + timedelta(hours=3)),
                (
                    "app",
                    VERSION,
                    "crashed",
                    "early",
                    "prod",
                    "python",
                    first - timedelta(microseconds=1),
                ),
                ("app", "v1", "exited", "alice", "prod", "python", second),
                ("app", "v1", "exited", "carl", "prod", "python", second),
                ("app", "v-unregistered", "exited", None, "prod", "python", second),
                ("app", None, "exited", "no-release", "prod", "python", second),
                ("private", VERSION, "crashed", "private", "prod", "python", second),
                ("app", VERSION, "unknown", "exclude", "prod", "python", second),
            ]
        ):
            row = parse_telemetry(
                Entry(
                    projects[project],
                    "session",
                    uuid4().hex,
                    0,
                    "",
                    orjson.dumps(
                        {
                            "sid": str(i),
                            "started": started.isoformat(),
                            "status": status,
                            "did": did,
                            "attrs": {"release": version, "environment": env, "platform": platform},
                            "errors": int(status == "crashed"),
                        }
                    ),
                ),
                Scrubber(),
            )
            assert isinstance(row, Session)
            session.add(row)
        for env, crash in (("prod", 2), ("staging", 4)):
            session.add(
                SessionAggregate(
                    project_id=projects["app"],
                    release=VERSION,
                    environment=env,
                    started_at=second,
                    received_at=second,
                    exited=10,
                    errored=1,
                    abnormal=1,
                    unhandled=1,
                    crashed=crash,
                )
            )
        match = issue(projects["app"], 1, started=first)
        mismatch = issue(projects["app"], 2, started=first)
        session.add_all((match, mismatch, issue(projects["private"], 1, started=first)))
        await session.flush()
        for issue_row, env, platform, timestamp in (
            (match, "prod", "python", first),
            (mismatch, "prod", "javascript", first),
            (mismatch, "staging", "python", first),
            (mismatch, "prod", "python", second),
        ):
            session.add(
                IssueOccurrence(
                    project_id=projects["app"],
                    issue_id=issue_row.id,
                    event_id=uuid4(),
                    timestamp=timestamp,
                    received_at=second,
                    level="error",
                    platform=platform,
                    release=VERSION,
                    environment=env,
                    tags={},
                )
            )

    report = await client.get(
        HEALTH,
        params={
            **WINDOW,
            "environment": "prod",
            "platform": "python",
            "compare": "v1",
            "minCrashFreeSessions": 51,
            "minCrashFreeUsers": 50,
            "groupBy": "platform",
        },
    )
    assert report.status_code == 200, report.text
    result = report.json()
    current = result["current"]
    assert result["start"] == first.isoformat().replace("+00:00", "Z")
    assert result["groupBy"] == "platform"
    assert current["totals"] == {
        "sessions": 4,
        "users": 2,
        "errors": 2,
        "aggregateSessions": 0,
        "aggregateCrashed": 0,
        "crashFreeSessions": 50,
        "crashFreeUsers": 50,
    }
    assert current["groups"] == [
        {
            "value": "python",
            "sessions": 4,
            "users": 2,
            "crashFreeSessions": 50,
            "crashFreeUsers": 50,
        }
    ]
    assert [point["sessions"] for point in current["series"]] == [1, 3, 0]
    assert [point["bucketStart"] for point in current["series"]] == [
        "2026-01-01T00:00:00Z",
        "2026-01-01T01:00:00Z",
        "2026-01-01T02:00:00Z",
    ]
    assert current["series"][-1]["crashFreeUsers"] is None
    assert current["adoption"] == {
        "sessions": pytest.approx(400 / 7),
        "users": pytest.approx(200 / 3),
    }
    assert current["violations"] == [{"metric": "crashFreeSessions", "actual": 50, "threshold": 51}]
    assert current["newIssues"] == {"count": 1, "issueIds": [match.id]}
    assert current["fixedIssues"] == {"count": 0, "issueIds": []}
    assert result["delta"] == {"crashFreeSessions": -50, "crashFreeUsers": -50}
    assert result["comparison"]["violations"] == []
    assert result["comparison"]["totals"]["sessions"] == 2

    report = await client.get(
        HEALTH, params={**WINDOW, "environment": "prod", "groupBy": "platform"}
    )
    assert report.status_code == 200, report.text
    current = report.json()["current"]
    assert current["totals"]["aggregateSessions"] == 15
    assert current["series"][1]["aggregateCrashed"] == 2
    assert [(group["value"], group["sessions"]) for group in current["groups"]] == [
        ("python", 4),
        (None, 2),
        ("javascript", 1),
    ]
    report = await client.get(
        HEALTH, params={**WINDOW, "interval": "day", "groupBy": "environment"}
    )
    assert report.status_code == 200, report.text
    assert [group["value"] for group in report.json()["current"]["groups"]] == ["prod", "staging"]
    assert report.json()["current"]["series"][0]["aggregateSessions"] == 32

    empty = (
        await client.get(HEALTH, params={**WINDOW, "platform": "17", "minCrashFreeUsers": 99})
    ).json()
    assert empty["current"]["adoption"] == {"sessions": None, "users": None}
    assert empty["current"]["violations"] == []
    assert empty["current"]["totals"]["crashFreeSessions"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"project": ""},
        {"start": "2026-01-01T00:00:00"},
        {"end": "2026-01-01T00:00:00Z"},
        {"end": "2026-01-10T00:00:00Z"},
        {"interval": "minute"},
        {"groupBy": "release"},
        {"minCrashFreeSessions": 101},
    ],
)
async def test_release_health_rejects_invalid_input(release_api, params):
    _, client, *_ = release_api
    result = await client.get(HEALTH, params={**WINDOW, **params})
    assert result.status_code == 422, result.text


async def test_release_fixes_require_linked_resolved_issue_and_are_idempotent(release_api):
    db, client, projects, member, release_read = release_api
    async with db.transaction() as session:
        fixed = issue(projects["app"], 1, version="v1", status="resolved")
        open_issue = issue(projects["app"], 2)
        foreign = issue(projects["unlinked"], 1, status="resolved")
        session.add_all((fixed, open_issue, foreign))
    path = f"{HEALTH}fixes/"
    assert (await client.put(f"{path}{fixed.id}/", headers=member)).status_code == 403
    assert (await client.put(f"{path}{fixed.id}/", headers=release_read)).status_code == 403
    assert (await client.put(f"{path}{open_issue.id}/")).status_code == 409
    assert (await client.put(f"{path}{foreign.id}/")).status_code == 404
    for _ in range(2):
        assert (await client.put(f"{path}{fixed.id}/")).status_code == 204
    async with db.transaction() as session:
        reopened = await session.get(Issue, fixed.id)
        reopened.status = "unresolved"
    # A regression does not erase the earlier attribution, and retries do not move its date.
    assert (await client.put(f"{path}{fixed.id}/")).status_code == 204
    result = (await client.get(HEALTH, params={"project": "app", "environment": "prod"})).json()
    assert result["current"]["fixedIssues"] == {"count": 1, "issueIds": [fixed.id]}
    report = await client.get(HEALTH, params=WINDOW)
    assert report.json()["current"]["fixedIssues"]["count"] == 0


async def test_deploy_history_pagination_and_project_acl(release_api):
    _, client, _, member, release_read = release_api
    for params, headers, status in (
        ({"project": "unlinked"}, {}, 404),
        ({"project": "private"}, member, 404),
        ({"project": "app", "compare": "other"}, {}, 404),
        ({"project": "app"}, release_read, 403),
    ):
        assert (await client.get(HEALTH, params=params, headers=headers)).status_code == status
    assert (
        await client.get(DEPLOYS, params={"project": "private"}, headers=member)
    ).status_code == 404
    payload = {"environment": "production", "dateFinished": "2026-01-02T13:00:00+01:00"}
    assert (await client.post(DEPLOYS, json=payload, headers=member)).status_code == 403
    assert (await client.post(DEPLOYS, json=payload, headers=release_read)).status_code == 403
    for invalid, status in (
        ({"projects": ["app", "unlinked"]}, 404),
        ({"projects": []}, 422),
        ({"dateStarted": "2026-01-02T13:00:01+01:00"}, 422),
        ({"url": "javascript:alert(1)"}, 422),
    ):
        assert (await client.post(DEPLOYS, json={**payload, **invalid})).status_code == status
    assert (await client.get(DEPLOYS)).json() == []
    all_projects = await client.post(
        DEPLOYS, json={**payload, "name": "First", "url": "https://example.com/run/1"}
    )
    private = await client.post(
        DEPLOYS, json={**payload, "projects": ["private"], "environment": "canary"}
    )
    app = await client.post(DEPLOYS, json={**payload, "projects": ["app", "app"]})
    for result in (all_projects, private, app):
        assert result.status_code == 201, result.text
        assert result.json()["dateFinished"] == "2026-01-02T12:00:00Z"
    all_rows = (await client.get(DEPLOYS)).json()
    assert all_rows == [app.json(), private.json(), all_projects.json()]
    assert (await client.get(DEPLOYS, headers=member)).json() == [app.json(), all_projects.json()]
    assert (
        await client.get(DEPLOYS, params={"project": "private", "environment": "canary"})
    ).json() == [private.json()]
    assert (await client.get(DEPLOYS, params={"limit": 1, "offset": 1})).json() == [private.json()]
    assert (await client.get(DEPLOYS, params={"limit": 0})).status_code == 422
