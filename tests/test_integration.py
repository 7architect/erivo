import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import orjson
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.models import Event, EventReceipt
from erivo.domains.identity.service import IdentityService
from erivo.domains.ingest.buffer import EventBuffer
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.runners.api import create_app

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def services():
    with (
        PostgresContainer("postgres:17-alpine", driver="asyncpg") as pg,
        RedisContainer("valkey/valkey:8-alpine") as redis,
    ):
        db = pg.get_connection_url()
        url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"
        previous = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = db
        command.upgrade(Config("alembic.ini"), "head")
        try:
            yield db, url
        finally:
            if previous is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous


async def test_ingest_pipeline_and_repeat(services, tmp_path):
    db, url = services
    settings = Settings(
        DATABASE_URL=db,
        VALKEY_URL=url,
        SERVER_ROLE="api",
        FILE_STORAGE_PATH=str(tmp_path),
        STORE_PER_ISSUE_HOURLY=1,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        container = app.state.container
        identity = await container.get(IdentityService)
        await identity.create_user(
            "test@example.com",
            "secure-password",
            is_superuser=True,
        )
        buffer = await container.get(EventBuffer)
        pipeline = await container.get(IngestPipelineService)
        database = await container.get(Database)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/0/auth/login/",
                json={"email": "test@example.com", "password": "secure-password"},
            )
            headers = {"Authorization": "Bearer " + login.json()["token"]}
            org = await client.post(
                "/api/0/organizations/",
                json={"name": "Test", "slug": "test"},
                headers=headers,
            )
            assert org.status_code == 201, org.text
            project = await client.post(
                "/api/0/organizations/test/projects/",
                json={"name": "App", "slug": "app"},
                headers=headers,
            )
            assert project.status_code == 201, project.text
            created = project.json()
            key = created["keys"][0]["public"]
            project_id = created["id"]

            for _ in range(2):
                event_id = uuid4().hex
                event = orjson.dumps(
                    {
                        "event_id": event_id,
                        "message": "failure",
                        "release": "1",
                        "tags": {"stage": "test"},
                    }
                )
                envelope = (
                    orjson.dumps({"event_id": event_id})
                    + b"\n"
                    + orjson.dumps({"type": "event", "length": len(event)})
                    + b"\n"
                    + event
                )
                result = await client.post(
                    f"/api/{project_id}/envelope/?sentry_key={key}",
                    content=envelope,
                )
                assert result.status_code == 200, result.text

            batch = await buffer.take(500, 100)
            assert len(batch) == 2
            await pipeline.persist_batch(batch)
            await pipeline.persist_batch(batch)
            await buffer.ack(batch)

            issues = await client.get(
                "/api/0/organizations/test/issues/",
                headers=headers,
            )
            assert issues.status_code == 200, issues.text
            assert len(issues.json()) == 1
            assert issues.json()[0]["count"] == "2"
            issue_id = issues.json()[0]["id"]

            detail = await client.get(
                f"/api/0/organizations/test/issues/{issue_id}/",
                headers=headers,
            )
            assert detail.status_code == 200, detail.text

            tags = await client.get(
                f"/api/0/issues/{issue_id}/tags/",
                headers=headers,
            )
            assert tags.status_code == 200, tags.text
            assert any(item["key"] == "stage" for item in tags.json())

            tag_values = await client.get(
                f"/api/0/issues/{issue_id}/tags/stage/values/",
                headers=headers,
            )
            assert tag_values.status_code == 200, tag_values.text
            assert tag_values.json()[0]["value"] == "test"

            issue_stats = await client.get(
                f"/api/0/issues/{issue_id}/stats/",
                headers=headers,
            )
            assert issue_stats.status_code == 200, issue_stats.text

            issue_events = await client.get(
                f"/api/0/organizations/test/issues/{issue_id}/events/",
                headers=headers,
            )
            assert issue_events.status_code == 200, issue_events.text
            assert len(issue_events.json()) == 1

            latest = await client.get(
                f"/api/0/organizations/test/issues/{issue_id}/events/latest/",
                headers=headers,
            )
            assert latest.status_code == 200, latest.text
            assert latest.json()["message"] == "failure"

            stored_event_id = issue_events.json()[0]["eventID"]
            project_event = await client.get(
                f"/api/0/projects/test/app/events/{stored_event_id}/",
                headers=headers,
            )
            assert project_event.status_code == 200, project_event.text

            async with database.session() as session:
                events = await session.scalar(select(func.count()).select_from(Event))
                receipts = await session.scalar(select(func.count()).select_from(EventReceipt))
            assert events == 1
            assert receipts == 2


async def test_management_endpoints(services, tmp_path):
    db, url = services
    settings = Settings(
        DATABASE_URL=db,
        VALKEY_URL=url,
        SERVER_ROLE="api",
        FILE_STORAGE_PATH=str(tmp_path),
    )
    suffix = uuid4().hex[:8]
    email = f"manager-{suffix}@example.com"
    org_slug = f"manage-{suffix}"
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        container = app.state.container
        identity = await container.get(IdentityService)
        await identity.create_user(email, "secure-password", is_superuser=True)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/0/auth/login/",
                json={"email": email, "password": "secure-password"},
            )
            headers = {"Authorization": "Bearer " + login.json()["token"]}

            me = await client.get("/api/0/auth/me/", headers=headers)
            assert me.status_code == 200, me.text
            assert me.json()["email"] == email

            created_token = await client.post(
                "/api/0/auth/tokens/",
                json={"name": "ci", "scopes": ["project:read"]},
                headers=headers,
            )
            assert created_token.status_code == 201, created_token.text

            tokens = await client.get("/api/0/auth/tokens/", headers=headers)
            assert tokens.status_code == 200, tokens.text

            org = await client.post(
                "/api/0/organizations/",
                json={"name": "Manage", "slug": org_slug},
                headers=headers,
            )
            assert org.status_code == 201, org.text
            org_id = org.json()["id"]

            fetched_org = await client.get(
                f"/api/0/organizations/{org_slug}/",
                headers=headers,
            )
            assert fetched_org.status_code == 200, fetched_org.text

            updated_org = await client.put(
                f"/api/0/organizations/{org_slug}/",
                json={"name": "Manage updated"},
                headers=headers,
            )
            assert updated_org.status_code == 200, updated_org.text

            project = await client.post(
                f"/api/0/organizations/{org_slug}/projects/",
                json={"name": "App", "slug": "app"},
                headers=headers,
            )
            assert project.status_code == 201, project.text
            project_id = project.json()["id"]

            projects = await client.get(
                f"/api/0/organizations/{org_slug}/projects/",
                headers=headers,
            )
            assert projects.status_code == 200, projects.text
            assert len(projects.json()) == 1

            fetched_project = await client.get(
                f"/api/0/projects/{org_slug}/app/",
                headers=headers,
            )
            assert fetched_project.status_code == 200, fetched_project.text

            keys = await client.get(
                f"/api/0/projects/{org_slug}/app/keys/",
                headers=headers,
            )
            assert keys.status_code == 200, keys.text
            assert keys.json()[0]["public"]

            new_key = await client.post(
                f"/api/0/projects/{org_slug}/app/keys/",
                json={"label": "ci", "is_active": True},
                headers=headers,
            )
            assert new_key.status_code == 201, new_key.text
            key_id = new_key.json()["id"]

            updated_key = await client.put(
                f"/api/0/projects/{org_slug}/app/keys/{key_id}/",
                json={"label": "ci2", "is_active": False},
                headers=headers,
            )
            assert updated_key.status_code == 200, updated_key.text

            release = await client.post(
                f"/api/0/organizations/{org_slug}/releases/",
                json={"version": "1.0.0", "projects": ["app"]},
                headers=headers,
            )
            assert release.status_code == 201, release.text
            assert release.json()["version"] == "1.0.0"

            releases = await client.get(
                f"/api/0/organizations/{org_slug}/releases/",
                headers=headers,
            )
            assert releases.status_code == 200, releases.text
            assert len(releases.json()) == 1

            release_files = await client.get(
                f"/api/0/organizations/{org_slug}/releases/1.0.0/files/",
                headers=headers,
            )
            assert release_files.status_code == 200, release_files.text

            rule = await client.post(
                f"/api/0/projects/{org_slug}/app/rules/",
                json={
                    "name": "webhook",
                    "kind": "new_issue",
                    "actions": [{"type": "webhook", "url": "http://example.com"}],
                },
                headers=headers,
            )
            assert rule.status_code == 201, rule.text
            rule_id = rule.json()["id"]

            rules = await client.get(
                f"/api/0/projects/{org_slug}/app/rules/",
                headers=headers,
            )
            assert rules.status_code == 200, rules.text
            assert len(rules.json()) == 1

            deleted_rule = await client.delete(
                f"/api/0/projects/{org_slug}/app/rules/{rule_id}/",
                headers=headers,
            )
            assert deleted_rule.status_code == 204, deleted_rule.text

            org_stats = await client.get(
                f"/api/0/organizations/{org_slug}/stats/",
                headers=headers,
            )
            assert org_stats.status_code == 200, org_stats.text

            project_stats = await client.get(
                f"/api/0/projects/{org_slug}/app/stats/",
                headers=headers,
            )
            assert project_stats.status_code == 200, project_stats.text

            deleted_key = await client.delete(
                f"/api/0/projects/{org_slug}/app/keys/{key_id}/",
                headers=headers,
            )
            assert deleted_key.status_code == 204, deleted_key.text

            assert project_id
            assert org_id


async def test_merge_issues(services, tmp_path):
    db, url = services
    settings = Settings(
        DATABASE_URL=db,
        VALKEY_URL=url,
        SERVER_ROLE="api",
        FILE_STORAGE_PATH=str(tmp_path),
    )
    suffix = uuid4().hex[:8]
    email = f"merge-{suffix}@example.com"
    org_slug = f"merge-{suffix}"
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        container = app.state.container
        identity = await container.get(IdentityService)
        await identity.create_user(email, "secure-password", is_superuser=True)
        buffer = await container.get(EventBuffer)
        pipeline = await container.get(IngestPipelineService)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/0/auth/login/",
                json={"email": email, "password": "secure-password"},
            )
            headers = {"Authorization": "Bearer " + login.json()["token"]}
            await client.post(
                "/api/0/organizations/",
                json={"name": "Merge", "slug": org_slug},
                headers=headers,
            )
            project = await client.post(
                f"/api/0/organizations/{org_slug}/projects/",
                json={"name": "App", "slug": "app"},
                headers=headers,
            )
            project_id = project.json()["id"]
            key = project.json()["keys"][0]["public"]
            me = (await client.get("/api/0/auth/me/", headers=headers)).json()
            rule = await client.post(
                f"/api/0/projects/{org_slug}/app/ownership/",
                json={
                    "matcher": "title",
                    "pattern": "failure*",
                    "assignee_user_id": me["id"],
                },
                headers=headers,
            )
            assert rule.status_code == 201, rule.text

            for fingerprint, tag in (("a", "a"), ("a", "a"), ("b", "b")):
                event_id = uuid4().hex
                event = orjson.dumps(
                    {
                        "event_id": event_id,
                        "message": f"failure {tag}",
                        "fingerprint": [fingerprint],
                        "tags": {"kind": tag},
                    }
                )
                result = await client.post(
                    f"/api/{project_id}/envelope/?sentry_key={key}",
                    content=(
                        orjson.dumps({"event_id": event_id})
                        + b"\n"
                        + orjson.dumps({"type": "event", "length": len(event)})
                        + b"\n"
                        + event
                    ),
                )
                assert result.status_code == 200, result.text

            trace_id = uuid4().hex
            started_at = (datetime.now(UTC) - timedelta(minutes=1)).timestamp()
            transaction = orjson.dumps(
                {
                    "event_id": uuid4().hex,
                    "transaction": "/checkout",
                    "start_timestamp": started_at,
                    "timestamp": started_at + 0.2,
                    "contexts": {"trace": {"trace_id": trace_id, "span_id": uuid4().hex[:16]}},
                    "spans": [
                        {
                            "span_id": uuid4().hex[:16],
                            "op": "db",
                            "description": "SELECT 1",
                            "start_timestamp": started_at,
                            "timestamp": started_at + 0.1,
                        }
                    ],
                }
            )
            await client.post(
                f"/api/{project_id}/envelope/?sentry_key={key}",
                content=(
                    orjson.dumps({"event_id": uuid4().hex})
                    + b"\n"
                    + orjson.dumps({"type": "transaction", "length": len(transaction)})
                    + b"\n"
                    + transaction
                ),
            )

            replay_id = uuid4().hex
            for kind, payload in (
                (
                    "replay_event",
                    {"replay_id": replay_id, "segment_id": 0, "timestamp": started_at},
                ),
                (
                    "replay_recording",
                    {
                        "replay_id": replay_id,
                        "segment_id": 0,
                        "events": [
                            {
                                "type": 2,
                                "timestamp": int(started_at * 1000),
                                "data": {"node": {"type": 0, "id": 1, "childNodes": []}},
                            }
                        ],
                    },
                ),
                (
                    "profile",
                    {"profile": {"samples": []}, "platform": "python", "timestamp": started_at},
                ),
                (
                    "trace_metric",
                    {
                        "items": [
                            {
                                "timestamp": started_at,
                                "trace_id": trace_id,
                                "name": "test.requests",
                                "value": 1,
                                "type": "counter",
                                "attributes": {},
                            }
                        ]
                    },
                ),
            ):
                item = orjson.dumps(payload)
                await client.post(
                    f"/api/{project_id}/envelope/?sentry_key={key}",
                    content=(
                        orjson.dumps({"event_id": uuid4().hex})
                        + b"\n"
                        + orjson.dumps({"type": kind, "length": len(item)})
                        + b"\n"
                        + item
                    ),
                )

            batch = await buffer.take(500, 100)
            await pipeline.persist_batch(batch)
            await buffer.ack(batch)

            issues = (
                await client.get(
                    f"/api/0/organizations/{org_slug}/issues/",
                    headers=headers,
                )
            ).json()
            assert len(issues) == 2
            assert all(item["assignedTo"] for item in issues)
            target, source = sorted(issues, key=lambda item: int(item["count"]), reverse=True)

            url = f"/api/0/organizations/{org_slug}/issues/"
            first = await client.get(
                url,
                headers=headers,
                params={"project": ["missing", "app"], "sort": "freq", "limit": 1},
            )
            assert first.json() == [target]
            second = await client.get(first.links["next"]["url"], headers=headers)
            assert second.json() == [source]
            previous = await client.get(second.links["previous"]["url"], headers=headers)
            assert previous.json() == [target]
            invalid = await client.get(url, headers=headers, params={"statsPeriod": "bad"})
            assert invalid.status_code == 400

            merged = await client.post(
                f"/api/0/organizations/{org_slug}/issues/merge/",
                json={"target": int(target["id"]), "sources": [int(source["id"])]},
                headers=headers,
            )
            assert merged.status_code == 200, merged.text

            remaining = (
                await client.get(
                    f"/api/0/organizations/{org_slug}/issues/",
                    headers=headers,
                )
            ).json()
            assert len(remaining) == 1
            assert remaining[0]["id"] == target["id"]
            assert remaining[0]["count"] == "3"

            events = (
                await client.get(
                    f"/api/0/organizations/{org_slug}/issues/{target['id']}/events/",
                    headers=headers,
                )
            ).json()
            assert len(events) == 3

            trace = await client.get(
                f"/api/0/projects/{org_slug}/app/traces/{trace_id}/",
                headers=headers,
            )
            assert trace.status_code == 200, trace.text
            assert trace.json()["transaction_count"] == 1

            summary = await client.get(
                f"/api/0/projects/{org_slug}/app/transactions/summary/",
                headers=headers,
            )
            assert summary.status_code == 200, summary.text
            assert summary.json()["count"] == 1
            assert summary.json()["p50_ms"] == 200

            dashboard = await client.get(
                f"/api/0/organizations/{org_slug}/dashboard/",
                headers=headers,
            )
            assert dashboard.status_code == 200, dashboard.text
            assert dashboard.json()["transactions"]["count"] == 1

            dashboard = await client.get(
                f"/api/0/organizations/{org_slug}/dashboard/",
                params={"project": "app", "include_ingestion": "true"},
                headers=headers,
            )
            assert dashboard.status_code == 200, dashboard.text
            data = dashboard.json()
            points = data["ingestion"]["points"]
            assert data["ingestion"]["interval_seconds"] == 3600
            assert sum(point["count"] for point in points) == sum(
                item["count"] for item in data["outcomes"]
            )
            assert sum(point["accepted"] for point in points) >= 3

            view = await client.post(
                f"/api/0/organizations/{org_slug}/views/",
                json={"name": "My unresolved", "query": "is:unresolved"},
                headers=headers,
            )
            assert view.status_code == 201, view.text
            views = await client.get(
                f"/api/0/organizations/{org_slug}/views/",
                headers=headers,
            )
            assert views.status_code == 200, views.text
            assert views.json()[0]["name"] == "My unresolved"
            deleted = await client.delete(
                f"/api/0/organizations/{org_slug}/views/{view.json()['id']}/",
                headers=headers,
            )
            assert deleted.status_code == 204, deleted.text

            replays = await client.get(
                f"/api/0/projects/{org_slug}/app/replays/",
                headers=headers,
            )
            assert replays.status_code == 200, replays.text
            assert len(replays.json()) == 1
            replay_detail = await client.get(
                f"/api/0/projects/{org_slug}/app/replays/{replay_id}/",
                headers=headers,
            )
            assert replay_detail.status_code == 200, replay_detail.text
            assert len(replay_detail.json()["segments"]) == 2

            profiles = await client.get(
                f"/api/0/projects/{org_slug}/app/profiles/",
                headers=headers,
            )
            assert profiles.status_code == 200, profiles.text
            assert len(profiles.json()) == 1

            dashboard = await client.post(
                f"/api/0/organizations/{org_slug}/dashboards/",
                json={
                    "name": "My board",
                    "widgets": [{"type": "events", "title": "Events"}],
                    "shared": False,
                },
                headers=headers,
            )
            assert dashboard.status_code == 201, dashboard.text
            widgets = [
                {"type": "events", "title": "Events"},
                {
                    "type": "metric",
                    "title": "Latency",
                    "project_slug": "app",
                    "metric_name": "latency",
                    "metric_type": "distribution",
                    "metric_unit": "millisecond",
                    "display": "bars",
                },
                {
                    "type": "formula",
                    "title": "Acceptance rate",
                    "formula": "accepted / ingested",
                    "display": "line",
                    "width": "full",
                    "number_format": "percent",
                },
            ]
            updated = await client.put(
                f"/api/0/organizations/{org_slug}/dashboards/{dashboard.json()['id']}/",
                json={"name": "My board", "widgets": widgets},
                headers=headers,
            )
            assert updated.status_code == 200, updated.text
            boards = await client.get(
                f"/api/0/organizations/{org_slug}/dashboards/",
                headers=headers,
            )
            assert boards.status_code == 200, boards.text
            assert boards.json()[0]["name"] == "My board"
            saved_widgets = boards.json()[0]["widgets"]
            assert saved_widgets[0]["display"] == "auto"
            for index in (1, 2):
                assert {key: saved_widgets[index][key] for key in widgets[index]} == widgets[index]
            removed = await client.delete(
                f"/api/0/organizations/{org_slug}/dashboards/{dashboard.json()['id']}/",
                headers=headers,
            )
            assert removed.status_code == 204, removed.text

            metrics = await client.get(
                f"/api/0/projects/{org_slug}/app/metrics/",
                headers=headers,
            )
            assert metrics.status_code == 200, metrics.text
            assert len(metrics.json()) == 1
            metric_summary = await client.get(
                f"/api/0/projects/{org_slug}/app/metrics/summary/",
                headers=headers,
            )
            assert metric_summary.status_code == 200, metric_summary.text
            assert metric_summary.json()[0]["sum"] == 1
