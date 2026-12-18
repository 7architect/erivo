from unittest.mock import AsyncMock
from uuid import uuid4

import orjson
import pytest
from pydantic import ValidationError

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.events.storage import LocalStorage
from erivo.domains.ingest.buffer import Entry, ValkeyStreamBuffer
from erivo.domains.organizations.models import Organization
from erivo.domains.pipeline.fingerprint import fingerprint
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.projects.schemas import GroupingRules, ProjectUpdate


def error(*frames, platform="python", value="Invalid quantity"):
    return {
        "platform": platform,
        "exception": {
            "values": [{"type": "ValueError", "value": value, "stacktrace": {"frames": frames}}]
        },
    }


def test_stack_rules_apply_by_frame_platform_and_first_match():
    wrapper = {"filename": "wrapper.py", "function": "wrap", "in_app": True}
    app = {"filename": "orders.py", "function": "parse"}
    native = {
        "filename": r"C:\native\module.cc",
        "function": "dispatch",
        "platform": "native",
        "in_app": True,
    }
    event = error(wrapper, native, app)
    rules = GroupingRules.model_validate(
        {
            "stacktrace_rules": [
                {"match": {"platform": "native", "path": "C:/native/*"}, "action": "exclude"},
                {"match": {"platform": "native"}, "action": "in_app"},
                {"match": {"module": "missing", "path": "*"}, "action": "exclude"},
                {"match": {"platform": "python", "path": "wrapper.py"}, "action": "not_in_app"},
                {"match": {"platform": "python", "function": "par?e"}, "action": "in_app"},
            ]
        }
    )
    result = fingerprint(event, rules=rules)
    assert result.hash == fingerprint(error(app)).hash
    assert result.metadata["filename"] == "orders.py"
    assert fingerprint(event).hash != result.hash
    assert wrapper["in_app"] and native["in_app"] and "in_app" not in app
    assert fingerprint(error(wrapper), rules=rules).hash == fingerprint(error(wrapper)).hash


def test_builtin_noise_can_be_included_and_all_frames_can_be_excluded():
    event = error({"filename": "node:internal/task", "function": "task"}, platform="javascript")
    for action, strategy in [("in_app", "stack"), ("exclude", "message")]:
        rules = GroupingRules.model_validate(
            {"stacktrace_rules": [{"match": {"path": "node:internal/*"}, "action": action}]}
        )
        assert fingerprint(event, rules=rules).metadata["groupingStrategy"] == strategy
    assert fingerprint(event).metadata["groupingStrategy"] == "message"


def test_server_fingerprint_first_match_and_same_frame_selectors():
    order = {"abs_path": "/src/Orders.py", "function": "parse"}
    vendor = {"abs_path": "/vendor/Main.py", "function": "dispatch"}
    event = error(order, vendor)
    rules = GroupingRules.model_validate(
        {
            "fingerprint_rules": [
                {
                    "match": {"frame": {"path": "*/Orders.py", "function": "dispatch"}},
                    "fingerprint": ["wrong-frame"],
                },
                {
                    "match": {
                        "platform": "python",
                        "message": "*quantity",
                        "exception_type": "ValueError",
                        "frame": {"path": "*/Orders.py", "function": "parse"},
                    },
                    "fingerprint": ["orders"],
                },
                {"match": {"platform": "python"}, "fingerprint": ["fallback"]},
            ]
        }
    )
    result = fingerprint(event, rules=rules)
    assert result.hash == fingerprint({"fingerprint": ["orders"]}).hash
    assert result.metadata["groupingStrategy"] == "server_rule"
    assert (
        fingerprint(error(vendor), rules=rules).hash
        == fingerprint({"fingerprint": ["fallback"]}).hash
    )
    assert fingerprint(event | {"platform": "java"}, rules=rules).hash == fingerprint(event).hash


def test_default_placeholder_composes_with_stack_rules_but_sdk_stays_stable():
    frame = {"module": "orders", "function": "parse"}
    vendor = {"module": "vendor", "function": "wrap", "in_app": True}
    event = error(frame, vendor)
    rules = GroupingRules.model_validate(
        {
            "stacktrace_rules": [{"match": {"module": "vendor"}, "action": "exclude"}],
            "fingerprint_rules": [
                {"match": {"platform": "python"}, "fingerprint": ["{{ default }}", "orders"]}
            ],
        }
    )
    assert (
        fingerprint(event, rules=rules).hash
        == fingerprint(error(frame) | {"fingerprint": ["{{ default }}", "orders"]}).hash
    )
    assert (
        fingerprint(event, grouping="stack_message", rules=rules).hash
        != fingerprint(event, rules=rules).hash
    )
    for sdk in (["custom"], ["{{ default }}"], ["{{ default }}", "custom"]):
        explicit = event | {"fingerprint": sdk}
        assert (
            fingerprint(explicit, grouping="stack_message", rules=rules).hash
            == fingerprint(explicit).hash
        )
        assert fingerprint(explicit, rules=rules).metadata["groupingStrategy"] == "sdk"


def test_rule_matching_is_bounded_and_skips_missing_or_nonstring_fields():
    rules = GroupingRules.model_validate(
        {"fingerprint_rules": [{"match": {"frame": {"function": "m*"}}, "fingerprint": ["m"]}]}
    )
    padding = [{"module": "vendor"}] * 128
    for frame in ({"function": "match"}, {"function": "m" * 1025}, {"function": ["match"]}):
        event = error(frame, *padding) if frame["function"] == "match" else error(frame)
        assert fingerprint(event, rules=rules).hash == fingerprint(event).hash
    assert (
        fingerprint(error(*padding, {"function": "match"}), rules=rules).metadata[
            "groupingStrategy"
        ]
        == "server_rule"
    )


@pytest.mark.parametrize(
    "settings",
    [
        {"stacktrace_rules": "path:foo => -group"},
        {"stacktrace_rules": [{"match": {"path": "*"}, "action": "exclude"}] * 21},
        {"stacktrace_rules": [{"match": {"path": "*"}, "action": "invalid"}]},
        {"stacktrace_rules": [{"match": {"regex": "x.*"}, "action": "exclude"}]},
        {"stacktrace_rules": [{"match": {"platform": None}, "action": "exclude"}]},
        {"fingerprint_rules": [{"match": {}, "fingerprint": ["x"]}]},
        {"fingerprint_rules": [{"match": {"frame": {}}, "fingerprint": ["x"]}]},
        *[
            {"fingerprint_rules": [{"match": {"message": "*"}, "fingerprint": values}]}
            for values in ([], ["x"] * 9, ["{{ default }}"] * 2, ["x\0y"], ["  "], [42])
        ],
        {"fingerprint_rules": [{"match": {"message": "x" * 129}, "fingerprint": ["x"]}]},
    ],
)
def test_invalid_rules_return_project_settings_validation_error(settings):
    with pytest.raises(ValidationError) as exc:
        ProjectUpdate(settings=settings)
    assert exc.value.errors()[0]["loc"][:2] == ("settings", next(iter(settings)))


async def test_worker_applies_rules_per_project_after_symbolication_and_scrubbing(tmp_path):
    from erivo.domains.pipeline.service import IngestPipelineService

    project_settings = {
        "scrub": {"email": True},
        "unrelated": "preserved",
        "fingerprint_rules": [
            {
                "match": {"message": "*Filtered?", "frame": {"path": "*/mapped.ts"}},
                "fingerprint": ["mapped"],
            },
            {
                "match": {"platform": "javascript", "message": "Content Security Policy*"},
                "fingerprint": ["csp"],
            },
        ],
    }
    assert ProjectUpdate(settings=project_settings).settings == project_settings
    settings = Settings(DATABASE_URL="sqlite+aiosqlite:///:memory:", VALKEY_URL="")
    database = Database(settings)
    redis = create_valkey("")
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                Project(
                    id=i, organization_id=1, name=f"Test {i}", slug=f"test-{i}", settings=config
                )
                for i, config in enumerate((project_settings, {}, {"fingerprint_rules": 42}), 1)
            )
        storage = LocalStorage(str(tmp_path))
        symbolicator = Symbolicator(database, storage, settings)
        mapped = error({"filename": "src/mapped.ts"}, value="Invalid alice@example.com")
        symbolicator.symbolicate = AsyncMock(return_value=orjson.dumps(mapped))
        pipeline = IngestPipelineService(
            database, ValkeyStreamBuffer(redis, "test", 20), storage, symbolicator, redis, settings
        )
        prepared = await pipeline._prepare(
            [
                Entry(
                    i,
                    "event",
                    uuid4().hex,
                    1_767_225_600_000,
                    "",
                    orjson.dumps(
                        error({"filename": "bundle.js"}, value="Invalid alice@example.com")
                    ),
                )
                for i in (1, 2, 3)
            ]
            + [
                Entry(
                    1,
                    "security",
                    uuid4().hex,
                    1_767_225_600_000,
                    "",
                    b'{"csp-report":{"effective-directive":"script-src"}}',
                )
            ]
        )
        first, second, third, csp = [event.group for event in prepared.events]
        assert first.metadata["value"] == "Invalid [Filtered]"
        assert first.hash == fingerprint({"fingerprint": ["mapped"]}).hash
        assert second.hash == third.hash == fingerprint(mapped).hash
        assert csp.hash == fingerprint({"fingerprint": ["csp"]}).hash
    finally:
        await database.dispose()
        await redis.aclose()
