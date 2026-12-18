from datetime import UTC, datetime, timedelta
from uuid import uuid4

import orjson
import pytest
import zstandard
from sqlalchemy import select

from erivo.api.errors import DomainError
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.alerts.models import NotificationOutbox, NotificationTrigger
from erivo.domains.events.models import Event
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.ingest.buffer import Entry
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueStatBucket
from erivo.domains.organizations.models import Organization
from erivo.domains.performance.controller import PerformanceRegressionOut
from erivo.domains.performance.service import PerformanceService
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.detectors import detect_performance_findings
from erivo.domains.telemetry.models import Transaction
from erivo.domains.telemetry.spans import StreamedSpanRepository, parse_spans


@pytest.fixture
async def resources(tmp_path):
    settings = Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'performance.db'}")
    database = Database(settings)
    try:
        await database.create_schema()
        async with database.transaction() as session:
            session.add(Organization(id=1, name="Example", slug="example"))
            await session.flush()
            session.add_all(
                [
                    Project(
                        id=1,
                        organization_id=1,
                        name="A",
                        slug="a",
                        settings={"scrub": {"email": True}},
                    ),
                    Project(id=2, organization_id=1, name="B", slug="b"),
                ]
            )
        yield database, PerformanceService(database, settings)
    finally:
        await database.dispose()


def _span(index, start, duration, *, op, data=None, description=None, parent=None):
    return {
        "span_id": f"{index:016x}",
        "parent_span_id": parent,
        "op": op,
        "description": description,
        "start_timestamp": start.timestamp(),
        "timestamp": (start + timedelta(milliseconds=duration)).timestamp(),
        "data": data or {},
    }


def _transaction(start, duration, *, project_id=1, name="checkout", environment="prod", **extra):
    return Transaction(
        id=uuid4(),
        project_id=project_id,
        name=name,
        environment=environment,
        started_at=start,
        finished_at=start + timedelta(milliseconds=duration),
        duration_ms=duration,
        received_at=start + timedelta(milliseconds=duration),
        payload=extra.pop("payload", {}),
        **extra,
    )


def test_http_payload_and_render_findings_require_matching_evidence():
    start = datetime.now(UTC)
    spans = [
        _span(1, start, 2500, op="http.client", data={"http.response.body.size": "2097152"}),
        _span(2, start, 5000, op="http.client", data={"cached": True}),
        _span(3, start, 2100, op="http.server"),
        _span(
            4,
            start,
            300,
            op="resource.script",
            data={"resource.render_blocking_status": "blocking"},
        ),
        _span(
            5,
            start + timedelta(seconds=1),
            300,
            op="resource.css",
            data={"resource.render_blocking_status": "blocking"},
        ),
    ]
    hits = detect_performance_findings(
        spans, started_at=start, measurements={"fcp": {"value": 500}}
    )
    assert {(hit.kind, int(hit.anchor, 16)) for hit in hits} == {
        ("slow_http", 1),
        ("large_http_payload", 1),
        ("render_blocking", 4),
    }


async def test_classic_and_standalone_findings_use_real_issues_and_alerts(resources):
    database, service = resources
    now = datetime.now(UTC)
    start = now - timedelta(minutes=2)
    trace = uuid4()
    root = _span(1, start, 1300, op="db", description="select * from test where id=55")
    root["trace_id"] = trace.hex
    entry = Entry(1, "span", "", int(now.timestamp() * 1000), "", orjson.dumps(root))
    parent = "aabbccdd11223344"
    queries = [_span(2, start, 15, op="db", description="select id from orders", parent=parent)]
    for i in range(3, 8):
        t = start + timedelta(milliseconds=(i - 2) * 15)
        queries.append(
            _span(i, t, 15, op="db", description=f"select * from items where id={i}", parent=parent)
        )
    async with database.transaction() as session:
        session.add(_transaction(start, 100, spans=queries, tags={"customer": "a@example.com"}))
        await StreamedSpanRepository(session).save([(entry, parse_spans(entry, Scrubber()))])
    await service.check_due()
    await service._check_project(1, now + timedelta(minutes=6))
    async with database.transaction() as session:
        issues = {i.meta["performanceKind"]: i for i in await session.scalars(select(Issue))}
        assert set(issues) == {"slow_sql", "n_plus_one"}
        assert all(i.type == "performance" and i.times_seen == 1 for i in issues.values())
        assert len(list(await session.scalars(select(IssueOccurrence)))) == 2
        assert len(list(await session.scalars(select(IssueStatBucket)))) == 2
        notifications = list(await session.scalars(select(NotificationOutbox)))
        assert [n.kind for n in notifications] == ["new_issue", "new_issue"]
        snapshots = list(await session.scalars(select(NotificationTrigger)))
        assert any(n.tags == {"customer": "[Filtered]"} for n in snapshots)
        payloads = [
            orjson.loads(zstandard.decompress(e.payload))
            for e in await session.scalars(select(Event))
        ]
        assert all("select *" not in str(payload) for payload in payloads)
        assert any(p["contexts"]["performance"]["span_ids"] == [root["span_id"]] for p in payloads)
        issues["slow_sql"].status = "resolved"
        session.add(
            _transaction(
                start + timedelta(minutes=1), 2000, spans=[root | {"span_id": "0000000000000088"}]
            )
        )
    await service._check_project(1, now + timedelta(minutes=12))
    async with database.session() as session:
        issues = {i.meta["performanceKind"]: i for i in await session.scalars(select(Issue))}
        assert (issues["slow_sql"].status, issues["slow_sql"].times_seen) == ("unresolved", 2)
        assert list(
            await session.scalars(select(NotificationOutbox.kind).order_by(NotificationOutbox.id))
        ) == ["new_issue", "new_issue", "regression"]


async def test_regression_p95_confirmation_isolation_and_recovery(resources):
    database, service = resources
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    current = end - timedelta(minutes=30)
    baseline = end - timedelta(hours=2)
    async with database.transaction() as session:
        session.add_all([_transaction(baseline, 100) for _ in range(30)])
        session.add_all([_transaction(current, 100) for _ in range(18)])
        session.add_all([_transaction(current, ms) for ms in (450, 900)])
        session.add_all([_transaction(current, 2500, environment="other") for _ in range(20)])
        session.add_all(
            [
                _transaction(
                    current, 100_000, op="db", payload={"type": "erivo.streamed_span", "root": {}}
                )
                for _ in range(20)
            ]
        )
    checked = end + timedelta(minutes=7)
    await service._check_project(1, checked)
    await service._check_project(1, checked)
    admin = AuthenticatedUser(1, "owner@example.com", True, 1, ["*"])
    outsider = AuthenticatedUser(2, "outside@example.com", False, 2, ["*"])
    (row,) = await service.regressions(admin, "example", "a", 50)
    dto = PerformanceRegressionOut.model_validate(row).model_dump(mode="json", by_alias=True)
    assert (dto["status"], dto["currentP95Ms"], dto["baselineP95Ms"]) == ("detected", 450, 100)
    assert (dto["currentCount"], dto["baselineCount"]) == (20, 30)
    assert dto["windowEnd"].endswith("Z")
    assert await service.regressions(admin, "example", "b", 50) == []
    with pytest.raises(DomainError) as isolated:
        await service.confirm(admin, "example", "b", row.id)
    assert isolated.value.status == 404
    with pytest.raises(DomainError) as forbidden:
        await service.regressions(outsider, "example", "a", 50)
    assert forbidden.value.status == 403
    confirmed = await service.confirm(admin, "example", "a", row.id)
    assert confirmed.status == "confirmed"
    assert (await service.confirm(admin, "example", "a", row.id)).confirmed_at.replace(
        tzinfo=UTC
    ) == confirmed.confirmed_at
    async with database.transaction() as session:
        assert list(await session.scalars(select(Issue.times_seen))) == [1]
        session.add_all([_transaction(end + timedelta(minutes=10), 120) for _ in range(20)])
    await service._check_project(1, checked + timedelta(hours=1))
    (recovered,) = await service.regressions(admin, "example", "a", 50)
    assert recovered.status == "recovered"
    assert recovered.id == row.id and recovered.confirmed_at is not None
    with pytest.raises(DomainError) as closed:
        await service.confirm(admin, "example", "a", row.id)
    assert closed.value.status == 409


async def test_late_standalone_spans_complete_one_n_plus_one_issue(resources):
    database, service = resources
    now = datetime.now(UTC)
    start = now - timedelta(minutes=3)
    trace = uuid4()
    parent = "aabbccdd11223344"
    spans = [_span(1, start, 15, op="db", description="select id from orders", parent=parent)]
    for i in range(2, 8):
        t = start + timedelta(milliseconds=(i - 1) * 15)
        spans.append(
            _span(i, t, 15, op="db", description=f"select * from items where id={i}", parent=parent)
        )

    async def save(batch):
        payload = orjson.dumps({"items": [span | {"trace_id": trace.hex} for span in batch]})
        entry = Entry(1, "span", "", int(now.timestamp() * 1000), "", payload)
        async with database.transaction() as session:
            await StreamedSpanRepository(session).save([(entry, parse_spans(entry, Scrubber()))])

    await save([spans[0], *spans[2:6]])
    await service._check_project(1, now)
    async with database.session() as session:
        assert await session.scalar(select(Issue.id)) is None
    await save([spans[6]])
    await service._check_project(1, now + timedelta(minutes=6))
    await save([spans[1]])  # Earlier repeated span changes the first evidence ID, not the receipt.
    await service._check_project(1, now + timedelta(minutes=12))
    async with database.session() as session:
        (issue,) = await session.scalars(select(Issue))
        assert issue.meta["performanceKind"] == "n_plus_one"
        assert issue.times_seen == 1
