from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.service import IdentityService
from erivo.domains.telemetry.detectors import detect_performance_insights
from erivo.domains.telemetry.models import Transaction
from erivo.runners.api import create_app


def _span(index: int, sql: str, *, start_ms: float = 0, duration_ms: float = 10, **extra):
    return {
        "span_id": f"{index:016x}",
        "parent_span_id": "aabbccdd11223344",
        "op": "db.sql.query",
        "description": sql,
        "start_timestamp": 1_700_000_000 + start_ms / 1000,
        "timestamp": 1_700_000_000 + (start_ms + duration_ms) / 1000,
        **extra,
    }


def test_n_plus_one_uses_sequential_siblings_and_normalized_sql():
    variants = [
        "SELECT * FROM items_42 WHERE id = 12 AND name = 'value'",
        "select * from items_42 where id=$1 and name=$2",
        " /* nested /* comment */ ignored */ select * from items_42 where id=:id and name=?;",
        "SELECT * FROM items_42 WHERE id = 0xAF AND name = $q$don't expose$q$",
        "select * from items_42 where id=%(id)s and name=E'a\\'b' -- comment",
    ]
    source = _span(1, "select id from orders")
    repeated = [_span(i, sql, start_ms=(i - 1) * 10) for i, sql in enumerate(variants, start=2)]

    insights = detect_performance_insights([*reversed(repeated), source])

    assert [hint.model_dump(by_alias=True) for hint in insights] == [
        {
            "type": "n_plus_one",
            "query": "select * from items_42 where id = ? and name = ?",
            "spanIds": [span["span_id"] for span in repeated],
            "durationMs": 50,
        }
    ]


@pytest.mark.parametrize(
    "mode", ["parallel", "source_overlap", "count", "total", "no_source", "parent", "table"]
)
def test_n_plus_one_requires_enough_unambiguous_serial_evidence(mode):
    source = _span(1, "select id from orders", duration_ms=25 if mode == "source_overlap" else 10)
    repeated = [
        _span(
            i,
            f"select * from items where id = {i}",
            start_ms=(i - 1) * (5 if mode == "parallel" else 10),
            duration_ms=9.9 if mode == "total" else 10,
        )
        for i in range(2, 7)
    ]
    if mode == "count":
        repeated.pop()
    if mode == "parent":
        repeated[2]["parent_span_id"] = "different-parent"
    if mode == "table":
        repeated[2]["description"] = "select * from items_2 where id = 3"
    assert (
        detect_performance_insights(repeated if mode == "no_source" else [source, *repeated]) == []
    )


def test_slow_sql_supports_timestamps_and_structured_sql_text():
    spans = [
        _span(1, "select * from orders", duration_ms=999.999),
        _span(
            2,
            "database call",
            start_timestamp="2026-01-02T03:04:05Z",
            timestamp="2026-01-02T06:04:06+03:00",
            data={
                "db.query.text": """UPDATE "Order.2026" SET note = 'can''t' WHERE cost > 3.2e-2"""
            },
        ),
        _span(3, "select * from `SomeTable` where id = $1::int", duration_ms=1200),
    ]
    insights = detect_performance_insights(spans)
    assert [(hint.type, hint.query, hint.duration_ms, hint.span_ids) for hint in insights] == [
        ("slow_sql", "select * from `SomeTable` where id = ? :: int", 1200, [spans[2]["span_id"]]),
        (
            "slow_sql",
            'update "Order.2026" set note = ? where cost > ?',
            1000,
            [spans[1]["span_id"]],
        ),
    ]


def test_ignores_non_sql_cached_truncated_and_invalid_spans():
    spans = [
        None,
        _span(1, "select * from orders", duration_ms=1200, op="http.client"),
        _span(2, "select * from orders", duration_ms=1200, tags={"cached": "true"}),
        _span(3, "select * from orders", duration_ms=1200, op="db.connection"),
        _span(4, "select * from orders...", duration_ms=1200),
        _span(5, "select 'unterminated", duration_ms=1200),
        _span(6, "select 1 /* unterminated", duration_ms=1200),
        _span(7, "select * from orders", timestamp=float("nan")),
        _span(8, "select * from orders", timestamp=1),
        _span(9, "GET orders", duration_ms=1200, op="db.redis"),
        _span(10, "select 1; select 2", duration_ms=1200),
        _span(11, "select '" + "x" * 8192 + "'", duration_ms=1200),
        _span(12, "select * from orders", duration_ms=1200),
        _span(12, "select * from orders"),
    ]
    assert detect_performance_insights(spans) == []


def test_limits_insights_to_most_expensive_evidence():
    spans = [_span(i, "select 1", duration_ms=1000 + i) for i in range(1, 25)]
    insights = detect_performance_insights(spans)
    assert len(insights) == 20
    assert [hint.duration_ms for hint in insights] == list(range(1024, 1004, -1))


async def test_transaction_detail_exposes_insights_only_from_stored_spans(tmp_path):
    app = create_app(
        Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'erivo.db'}",
            VALKEY_URL="",
            SERVER_ROLE="api",
            FILE_STORAGE_PATH=str(tmp_path),
        )
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        database = await app.state.container.get(Database)
        await database.create_schema()
        identity = await app.state.container.get(IdentityService)
        await identity.create_user("test@example.com", "secure-password", is_superuser=True)
        login = await client.post(
            "/api/0/auth/login/", json={"email": "test@example.com", "password": "secure-password"}
        )
        client.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["token"]
        (
            await client.post("/api/0/organizations/", json={"name": "Demo", "slug": "demo"})
        ).raise_for_status()
        project = await client.post(
            "/api/0/organizations/demo/projects/", json={"name": "App", "slug": "app"}
        )
        project_id = project.raise_for_status().json()["id"]
        span = _span(1, "select * from orders where id = 42", duration_ms=1000)
        payload_only = _span(2, "select * from payload_only", duration_ms=2000)
        transaction_id, empty_id = uuid4(), uuid4()
        now = datetime.now(UTC)
        async with database.transaction() as session:
            for id_, spans in ((transaction_id, [span]), (empty_id, [])):
                session.add(
                    Transaction(
                        id=id_,
                        project_id=project_id,
                        name="GET /orders",
                        started_at=now,
                        received_at=now,
                        spans=spans,
                        payload={"spans": [payload_only]},
                    )
                )

        path = "/api/0/projects/demo/app/transactions/"
        detail = (await client.get(f"{path}{transaction_id}/")).raise_for_status().json()
        assert detail["spans"] == [span]
        assert detail["insights"] == [
            {
                "type": "slow_sql",
                "query": "select * from orders where id = ?",
                "spanIds": [span["span_id"]],
                "durationMs": 1000,
            }
        ]
        empty = (await client.get(f"{path}{empty_id}/")).raise_for_status().json()
        assert empty["insights"] == []
        listed = (await client.get(path)).raise_for_status().json()
        assert len(listed) == 2 and all("insights" not in item for item in listed)
        assert (await client.get(f"{path}{uuid4()}/")).status_code == 404
