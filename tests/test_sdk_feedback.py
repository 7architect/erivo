import json
from gzip import compress
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.ingest.buffer import EventBuffer
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.domains.telemetry.models import UserReport
from erivo.runners.api import create_app

FIXTURE = Path(__file__).parent / "fixtures/envelopes/browser-feedback.json"


@pytest.fixture
async def app_client(tmp_path):
    app = create_app(
        Settings(LITE_DATA_DIR=tmp_path, SERVER_ROLE="api", ENABLE_USER_REGISTRATION=True)
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        credentials = {"email": "sdk@example.org", "password": "sdk-test-password"}
        (await client.post("/api/0/auth/register/", json=credentials)).raise_for_status()
        login = (await client.post("/api/0/auth/login/", json=credentials)).raise_for_status()
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        (
            await client.post("/api/0/organizations/", json={"name": "Test", "slug": "test"})
        ).raise_for_status()
        yield client, app.state.container


async def create_project(client, slug):
    response = await client.post(
        "/api/0/organizations/test/projects/", json={"name": slug, "slug": slug}
    )
    project = response.raise_for_status().json()
    return project["id"], urlsplit(project["keys"][0]["dsn"]["public"])


async def submit(client, dsn, envelope):
    return await client.post(
        f"/api{dsn.path}/envelope/",
        params={"sentry_key": dsn.username},
        content=compress(envelope.encode()),
        headers={"Content-Encoding": "gzip"},
    )


def framed(item_type, item, envelope_id):
    return "\n".join(
        [json.dumps({"event_id": envelope_id}), json.dumps({"type": item_type}), json.dumps(item)]
    )


async def test_browser_sdk_feedback_and_legacy_user_report(app_client):
    client, container = app_client
    owner_id, owner_dsn = await create_project(client, "app")
    other_id, other_dsn = await create_project(client, "other")
    (
        await client.put("/api/0/projects/test/app/", json={"settings": {"scrub": {"email": True}}})
    ).raise_for_status()

    fixture = json.loads(FIXTURE.read_bytes())
    event_id = fixture["eventId"]
    feedback_id = fixture["feedbackId"]
    envelopes = {json.loads(body.splitlines()[1])["type"]: body for body in fixture["envelopes"]}
    feedback = json.loads(envelopes["feedback"].splitlines()[2])
    assert feedback_id != event_id

    buffer = await container.get(EventBuffer)
    worker = await container.get(IngestPipelineService)
    # The other DSN cannot attach a report to the original project, even with its IDs.
    forged = feedback | {"project_id": owner_id}
    standalone = {"contexts": {"feedback": {"message": "Not linked"}}}
    for dsn, body in (
        (other_dsn, framed("feedback", forged, feedback_id)),
        (owner_dsn, envelopes["feedback"]),
        (owner_dsn, envelopes["feedback"]),  # SDK/network retry
        (owner_dsn, framed("feedback", standalone, uuid4().hex)),
    ):
        (await submit(client, dsn, body)).raise_for_status()
    reports = await buffer.take(10, 100)
    assert [entry.type for entry in reports] == ["feedback", "feedback", "feedback"]
    await worker.persist_batch(reports)  # Simulate a commit before ACK.
    await worker.process(reports)

    legacy = {"event_id": event_id, "name": "Legacy user", "comments": "Legacy report"}
    for body in (envelopes["event"], framed("user_report", legacy, event_id)):
        (await submit(client, owner_dsn, body)).raise_for_status()
    batch = await buffer.take(10, 100)
    assert [entry.type for entry in batch] == ["event", "user_report"]
    await worker.process(batch)
    stats = await buffer.stats()
    assert stats["length"] == stats["pending"] == stats["dead"] == 0

    event = (await client.get(f"/api/0/projects/test/app/events/{event_id}/")).raise_for_status()
    issue_id = event.json()["groupID"]
    response = (await client.get(f"/api/0/issues/{issue_id}/user-reports/")).raise_for_status()
    modern, legacy_report = sorted(response.json(), key=lambda row: row["comments"], reverse=True)
    assert modern["project_id"] == owner_id
    assert UUID(modern["eventId"]).hex == event_id
    assert modern["name"] == "Checkout user"
    assert modern["email"] == "[Filtered]"
    assert modern["comments"] == "Please reply to [Filtered]"
    assert legacy_report["comments"] == "Legacy report"

    database = await container.get(Database)
    async with database.session() as session:
        stored = list((await session.scalars(select(UserReport))).all())
    assert sum(row.project_id == other_id for row in stored) == 1
    assert len(stored) == 3
    cleaned = next(row for row in stored if row.id == UUID(modern["id"]))
    assert cleaned.payload == {
        "name": "Checkout user",
        "email": "[Filtered]",
        "comments": "Please reply to [Filtered]",
    }
