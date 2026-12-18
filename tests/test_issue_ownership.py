from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import orjson
import pytest
from sqlalchemy import delete, select

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.storage import LocalStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.identity.models import User
from erivo.domains.ingest.auth import ProjectKeyCache
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue
from erivo.domains.issues.schemas import IssueUpdate
from erivo.domains.issues.search import IssueFilters
from erivo.domains.issues.service import IssueService
from erivo.domains.organizations.models import Membership, Organization, Team
from erivo.domains.pipeline.service import IngestPipelineService, _codeowners_match
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project, ProjectTeam
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.projects.schemas import OwnershipIn
from erivo.domains.projects.service import ProjectKeyLoader, ProjectService

MANAGER = AuthenticatedUser(1, "manager@example.com", False, 1, ["event:write"])
MEMBER = AuthenticatedUser(2, "member@example.com", False, 2, ["event:write"])


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'owners.db'}", VALKEY_URL="")
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add_all(
                [Organization(id=i, name=str(i), slug=f"org{i}") for i in (1, 2)]
                + [User(id=u.id, email=u.email, password_hash="unused") for u in (MANAGER, MEMBER)]
            )
            await session.flush()
            session.add_all(
                [Project(id=i, organization_id=1, name=str(i), slug=f"p{i}") for i in (1, 2)]
                + [
                    Team(id=i, organization_id=1 if i < 3 else 2, slug=f"t{i}", name=str(i))
                    for i in (1, 2, 3)
                ]
                + [
                    Membership(organization_id=1, user_id=1, role="manager"),
                    Membership(organization_id=1, user_id=2, role="member"),
                ]
            )
            await session.flush()
            session.add_all([ProjectTeam(project_id=1, team_id=i) for i in (1, 3)])
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            database,
            ValkeyStreamBuffer(redis, "owners", 20),
            storage,
            Symbolicator(database, storage, settings),
            redis,
            settings,
        )
        yield (
            database,
            pipeline,
            IssueService(database, redis),
            ProjectService(database, redis, ProjectKeyCache(ProjectKeyLoader(database)), Mock()),
        )
    finally:
        await database.dispose()
        await redis.aclose()


def event(group, *paths, project=1):
    return Entry(
        project,
        "event",
        uuid4().hex,
        int(datetime.now(UTC).timestamp() * 1000),
        "",
        orjson.dumps(
            {
                "exception": {
                    "values": [
                        {
                            "type": "ValueError",
                            "stacktrace": {
                                "frames": [{"filename": path, "in_app": True} for path in paths]
                            },
                        }
                    ]
                },
                "fingerprint": [group],
            }
        ),
    )


async def issue_ids(database):
    async with database.session() as session:
        return list(await session.scalars(select(Issue.id).order_by(Issue.project_id, Issue.id)))


async def test_manual_team_assignment_bulk_rollback_search_and_detach(resources):
    database, pipeline, issues, _ = resources
    await pipeline.persist_batch([event("first"), event("second", project=2)])
    first, second = await issue_ids(database)
    with pytest.raises(DomainError, match="Permission denied"):
        await issues.update(MEMBER, first, IssueUpdate(assignedTo="team:1"))
    for team in (2, 3):
        with pytest.raises(DomainError, match="Resource not found"):
            await issues.update(MANAGER, first, IssueUpdate(assignedTo=f"team:{team}"))
    with pytest.raises(DomainError, match="Resource not found"):
        await issues.bulk_update(MANAGER, [first, second], IssueUpdate(assignedTo="team:1"))
    assert (await issues.get(MANAGER, first)).assigned_to is None

    assigned = await issues.update(MANAGER, first, IssueUpdate(assignedTo="team:1"))
    assert assigned.assigned_to.model_dump() == {"id": "1", "type": "team"}
    for query, expected in [("assigned:team:1", first), ("assigned:none", second)]:
        result = await issues.list_issues(MANAGER, "org1", IssueFilters(query=query))
        assert [item.id for item in result.items] == [str(expected)]
    user = await issues.update(MANAGER, first, IssueUpdate(assignedTo="user:2"))
    assert user.assigned_to.model_dump() == {"id": "2", "type": "user"}
    await issues.update(MANAGER, first, IssueUpdate(assignedTo="team:1"))
    assert (await issues.update(MANAGER, first, IssueUpdate(assignedTo=None))).assigned_to is None
    await issues.update(MANAGER, first, IssueUpdate(assignedTo="team:1"))
    async with database.transaction() as session:
        await session.execute(delete(ProjectTeam).where(ProjectTeam.team_id == 1))
    assert (await issues.get(MANAGER, first)).assigned_to is None


async def test_codeowners_last_match_manual_precedence_and_no_reassignment(resources):
    database, pipeline, issues, projects = resources
    manual = await projects.create_ownership(
        MANAGER, "org1", "p1", OwnershipIn(matcher="path", pattern="manual.py", assignee_team_id=1)
    )
    rules = [
        OwnershipIn(matcher="path", pattern="*", assignee_user_id=2),
        OwnershipIn(matcher="path", pattern="/src/**", assignee_team_id=1),
    ]
    async with database.transaction() as session:
        repo = OwnershipRepository(session)
        imported = await repo.sync_codeowners(1, "codeowners", rules)
        assert await repo.sync_codeowners(1, "codeowners", rules) == imported
    await pipeline.persist_batch([event("a", "src/app.py")])
    await pipeline.persist_batch([event("b", "manual.py")])
    await pipeline.persist_batch([event("c", "tests/app.py")])
    a, b, c = await issue_ids(database)
    assert (await issues.get(MANAGER, a)).assigned_to.type == "team"
    assert (await issues.get(MANAGER, b)).assigned_to.type == "team"
    assert (await issues.get(MANAGER, c)).assigned_to.type == "user"
    await issues.update(MANAGER, a, IssueUpdate(assignedTo=None))
    await pipeline.persist_batch([event("a", "src/app.py")])
    assert (await issues.get(MANAGER, a)).assigned_to is None

    async with database.transaction() as session:
        await OwnershipRepository(session).sync_codeowners(1, "codeowners", [])
    listed = await projects.list_ownership(MANAGER, "org1", "p1")
    assert [rule.id for rule in listed if rule.is_active] == [manual.id]
    with pytest.raises(DomainError, match="Resource not found"):
        await projects.delete_ownership(MANAGER, "org1", "p2", manual.id)
    await projects.delete_ownership(MANAGER, "org1", "p1", manual.id)


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/deep/x.py", "/src/*", False),
        ("src/deep/x.py", "/src/", True),
        ("src/x.py", "/src/**/x.py", True),
        ("test/src/x.py", "/src/", False),
        ("test/src/x.py", "src/", True),
        ("test/src/x.py", "*.py", True),
        ("https://example.test/x.py", "*", False),
    ],
)
def test_codeowners_path_semantics(path, pattern, expected):
    assert _codeowners_match(path, pattern) == expected
