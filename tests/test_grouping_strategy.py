from uuid import uuid4

import orjson
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.issues.models import Issue
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.fingerprint import fingerprint
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.projects.schemas import ProjectUpdate


def error(value="Invalid quantity 123", *, stack=True):
    exception = {"type": "ValueError", "value": value}
    if stack:
        exception["stacktrace"] = {
            "frames": [
                {"module": "vendor", "function": "dispatch"},
                {"module": "orders", "function": "parse", "in_app": True},
            ]
        }
    return {"exception": {"values": [exception]}}


@pytest.mark.parametrize(
    ("event", "digest", "strategy"),
    [
        (error(), "44e9be7517239908836a1174f9d88f3f", "stack"),
        (error(stack=False), "a2a4852386c1df57698da385c667609e", "message"),
        ({"message": "Invalid quantity 123"}, "0364e1036f11b4cd5230d8f53cff9e8a", "message"),
        (error() | {"fingerprint": ["checkout"]}, "9b78af0bc73fbd23ae8c4028e4fc2c9b", "sdk"),
        (
            error() | {"fingerprint": ["{{ default }}", "checkout"]},
            "f3cdd045869428a32b8125711a83a711",
            "sdk",
        ),
        (error() | {"fingerprint": ["{{ default }}"]}, "44e9be7517239908836a1174f9d88f3f", "sdk"),
    ],
)
def test_legacy_hashes_and_strategies(event, digest, strategy):
    hashes = [fingerprint(event), fingerprint(event, grouping="default")]
    if strategy != "stack":
        hashes.append(fingerprint(event, grouping="stack_message"))
    for group in hashes:
        assert group.hash.hex() == digest
        assert group.metadata["groupingStrategy"] == strategy


def test_stack_message_distinguishes_normalized_causes():
    first = error()
    same_cause = error("Invalid  quantity 456")
    other_cause = error("Missing price 123")
    assert fingerprint(first).hash == fingerprint(other_cause).hash

    group = fingerprint(first, grouping="stack_message")
    assert group.metadata["groupingStrategy"] == "stack_message"
    assert group.hash != fingerprint(first).hash
    assert group.hash == fingerprint(same_cause, grouping="stack_message").hash
    assert group.hash != fingerprint(other_cause, grouping="stack_message").hash


@pytest.mark.parametrize("grouping", ["unknown", None, False, [], {}])
def test_project_update_rejects_invalid_grouping(grouping):
    with pytest.raises(ValidationError, match=r"settings\.grouping"):
        ProjectUpdate(settings={"grouping": grouping})


@pytest.mark.parametrize("grouping", [{}, {"grouping": "default"}, {"grouping": "stack_message"}])
def test_project_update_preserves_settings(grouping):
    settings = {"scrub": {"email": True}, **grouping}
    assert ProjectUpdate(settings=settings).settings == settings


async def test_worker_stores_project_grouping_strategy_after_scrub(tmp_path):
    settings = Settings(DATABASE_URL="sqlite+aiosqlite:///:memory:", VALKEY_URL="")
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(id=1, organization_id=1, name="Default", slug="default"),
                    Project(
                        id=2,
                        organization_id=1,
                        name="Stack message",
                        slug="stack-message",
                        settings={"grouping": "stack_message", "scrub": {"email": True}},
                    ),
                ]
            )
        storage = LocalStorage(str(tmp_path))
        pipeline = IngestPipelineService(
            database,
            ValkeyStreamBuffer(redis, "test", 20),
            storage,
            Symbolicator(database, storage, settings),
            redis,
            settings,
        )
        await pipeline.persist_batch(
            [
                Entry(
                    project_id,
                    "event",
                    uuid4().hex,
                    1_767_225_600_000,
                    "",
                    orjson.dumps(error(value)),
                )
                for project_id in (1, 2)
                for value in (
                    "Invalid quantity for alice@example.com",
                    "Invalid quantity for bob@example.com",
                    "Missing price",
                )
            ]
        )
        async with database.session() as session:
            issues = list(await session.scalars(select(Issue).order_by(Issue.project_id, Issue.id)))
        assert [(issue.project_id, issue.meta["groupingStrategy"]) for issue in issues] == [
            (1, "stack"),
            (2, "stack_message"),
            (2, "stack_message"),
        ]
        assert {issue.meta["value"] for issue in issues if issue.project_id == 2} == {
            "Invalid quantity for [Filtered]",
            "Missing price",
        }
    finally:
        await database.dispose()
        await redis.aclose()
