from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from dishka import Provider, Scope, make_async_container
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import DomainError, install_errors
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.models import Event
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.impact.controller import router
from erivo.domains.impact.schemas import ImpactQuery
from erivo.domains.impact.service import ImpactService
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.organizations.models import Membership, Organization
from erivo.domains.projects.models import Project
from erivo.domains.teams.models import PrivateProject

END = datetime(2026, 9, 15, 11, 37, 2, tzinfo=UTC)
START = END - timedelta(days=1)
USER = AuthenticatedUser(42, "admin@example.test", True, 1, ["event:read"])


def issue(id_: int, project: int = 1, *, title: str = "error", culprit: str = "handler") -> Issue:
    return Issue(
        id=id_,
        project_id=project,
        short_id=id_,
        title=title,
        culprit=culprit,
        level="error",
        platform="python",
        type="error",
        meta={"type": "ValueError"},
        first_seen=START,
        last_seen=END,
    )


def occurrence(
    session: AsyncSession,
    timestamp: datetime,
    *,
    user_key: str | None = None,
    stored: bool = True,
    environment: str = "prod",
    release: str = "1.1",
    tags: dict[str, str] | None = None,
) -> None:
    fields = dict(
        event_id=uuid4(),
        project_id=1,
        issue_id=1,
        timestamp=timestamp,
        received_at=END,
        level="error",
        platform="python",
        environment=environment,
        release=release,
    )
    session.add(IssueOccurrence(**fields, tags=tags or {}))
    if stored:
        session.add(Event(**fields, title="error", user_key=user_key, payload=b"do not decode"))


@pytest.fixture
async def database(tmp_path):
    database = Database(Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'impact.sqlite'}"))
    await database.create_schema()
    try:
        async with database.transaction() as session:
            session.add_all(
                [
                    Organization(id=1, name="Example", slug="example"),
                    Organization(id=2, name="Other", slug="other"),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="Site", slug="site"),
                    Project(id=2, organization_id=1, name="Other", slug="other"),
                ]
            )
            await session.flush()
            session.add(issue(1))
        yield database
    finally:
        await database.dispose()


async def test_window_counts_use_occurrences_and_not_sampling_or_receive_time(database):
    async with database.transaction() as session:
        occurrence(session, START - timedelta(microseconds=1), user_key="previous-identity")
        occurrence(session, START, user_key="same-identity", tags={"browser": "Chrome"})
        occurrence(session, START + timedelta(hours=1, microseconds=-1), user_key="same-identity")
        occurrence(
            session,
            START + timedelta(hours=1),
            stored=False,
            tags={
                "browser.name": "Firefox",
                "os": "Linux",
                "region": "eu",
                "user": "hidden",
                "api_token": "secret",
                "device.class": "[Filtered]",
            },
        )
        occurrence(session, START + timedelta(hours=2), environment="dev")
        occurrence(session, END, user_key="outside")
        occurrence(session, START - timedelta(days=1, microseconds=1), user_key="too-early")
        # Legacy event without a fact cannot be recovered into the complete counting population.
        session.add(
            Event(
                event_id=uuid4(),
                received_at=END,
                timestamp=START,
                project_id=1,
                issue_id=1,
                level="error",
                platform="python",
                title="legacy",
                user_key="legacy",
                environment="prod",
                release="legacy",
                payload=b"opaque",
            )
        )

    report = await ImpactService(database).get(
        USER, 1, ImpactQuery(period="24h", end=END, environment="prod")
    )
    current, previous = report.current, report.previous
    assert (current.start, current.end, previous.end) == (START, END, START)
    assert (current.events, previous.events, report.event_delta) == (3, 1, 2)
    assert (current.users, previous.users, report.user_delta) == (1, 1, None)
    assert current.quality.payload_coverage == pytest.approx(2 / 3)
    assert current.quality.identified_events == 2
    assert current.quality.users_partial
    assert not previous.quality.users_partial
    assert [point.events for point in current.series] == [2, 1] + [0] * 22
    assert previous.series[-1].events == 1
    assert [(row.value, row.events) for row in current.releases] == [("1.1", 3)]
    assert [(row.value, row.events) for row in current.environments] == [("prod", 3)]
    assert [(row.value, row.events) for row in current.browsers] == [("Chrome", 1), ("Firefox", 1)]
    assert [row.value for row in current.operating_systems] == ["Linux"]
    assert [(tag.key, tag.value) for tag in current.top_tags] == [("region", "eu")]
    assert "same-identity" not in report.model_dump_json()


async def test_user_change_empty_window_and_scrub_policy(database):
    async with database.transaction() as session:
        occurrence(session, START, user_key="one")
        occurrence(session, START, user_key="two")
    service = ImpactService(database)
    query = ImpactQuery(period="24h", end=END)
    report = await service.get(USER, 1, query)
    assert report.current.users == 2
    assert report.previous.users == 0
    assert report.user_delta == 2
    assert report.previous.quality.payload_coverage is None

    async with database.transaction() as session:
        project = await session.get(Project, 1)
        project.settings = {"scrub": {"email": True}}
    report = await service.get(USER, 1, query)
    assert report.current.events == report.current.quality.stored_events == 2
    assert report.current.users is None
    assert report.current.quality.identified_events is None
    assert report.current.quality.users_partial
    assert report.user_delta is None


async def test_similarity_stays_in_project_and_requires_authorized_issue(database):
    async with database.transaction() as session:
        session.add_all(
            [
                issue(2, title="changed error"),
                issue(3, culprit="different"),
                issue(4, project=2),
                issue(5, title="unrelated", culprit="different"),
            ]
        )
    service = ImpactService(database)
    query = ImpactQuery(end=END)
    report = await service.get(USER, 1, query, "example")
    assert [(item.id, item.short_id, item.reason) for item in report.similar_issues] == [
        ("2", "SITE-2", "same_culprit_and_exception"),
        ("3", "SITE-3", "same_title"),
    ]
    with pytest.raises(DomainError) as wrong_org:
        await service.get(USER, 1, query, "other")
    assert wrong_org.value.status == 404
    with pytest.raises(DomainError) as nonmember:
        await service.get(AuthenticatedUser(99, "x", False, 2, ["event:read"]), 1, query)
    assert nonmember.value.status == 403


async def test_member_without_project_access_cannot_read_impact(database):
    member = AuthenticatedUser(42, "member@example.test", False, 2, ["event:read"])
    async with database.transaction() as session:
        session.add(User(id=member.id, email=member.email, password_hash="unused"))
        await session.flush()
        session.add(Membership(organization_id=1, user_id=member.id, role="member"))
        session.add(PrivateProject(project_id=1))
    with pytest.raises(DomainError) as denied:
        await ImpactService(database).get(member, 1, ImpactQuery(end=END))
    assert denied.value.status == 404


async def test_rankings_bounded_for_sample_only_issue(database):
    async with database.transaction() as session:
        for index in range(12):
            value = f"value-{index:02}"
            occurrence(session, START, stored=False, release=value, tags={"region": value})
    report = await ImpactService(database).get(USER, 1, ImpactQuery(end=END))
    window = report.current
    assert window.events == 12
    assert window.quality.stored_events == window.quality.identified_events == 0
    assert window.quality.payload_coverage == 0
    assert window.users is None and window.quality.users_partial
    assert [row.value for row in window.releases] == [f"value-{i:02}" for i in range(10)]
    assert [tag.value for tag in window.top_tags] == [f"value-{i:02}" for i in range(10)]


@pytest.mark.parametrize("scopes, status", [(["event:read"], 200), (["project:read"], 403)])
async def test_api_query_scope_and_camel_case(database, scopes, status):
    app = FastAPI()
    app.include_router(router, prefix="/api/0")
    install_errors(app)
    provider = Provider(scope=Scope.APP)
    provider.provide(lambda: ImpactService(database), provides=ImpactService)
    provider.provide(lambda: replace(USER, scopes=scopes), provides=AuthenticatedUser)
    container = make_async_container(provider)
    setup_dishka(container, app)
    url = "/api/0/organizations/example/issues/1/impact/"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(url, params={"period": "24h", "end": END.isoformat()})
            assert response.status_code == status
            if status != 200:
                return
            body = response.json()
            assert body["current"]["quality"]["scope"] == "retainedOccurrences"
            assert len(body["current"]["series"]) == 24
            assert body["similarIssues"] == []
            assert (await client.get(url, params={"period": "90d"})).status_code == 422
            assert (await client.get(url, params={"end": "2026-09-15T11:37:02"})).status_code == 422
    finally:
        await container.close()
