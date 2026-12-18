import json
from datetime import UTC, datetime
from gzip import compress
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
import sentry_sdk
from sentry_sdk import logger, metrics
from sentry_sdk.crons import capture_checkin
from sentry_sdk.session import Session
from sentry_sdk.transport import Transport

from erivo.core.settings import Settings
from erivo.domains.ingest.buffer import EventBuffer
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.runners.api import create_app
from examples.sdk_wire import envelope, legacy_feedback, legacy_profile, replay_recording

PROJECT = "/api/0/projects/test/app"
RELEASE = "matrix@1"


class CaptureTransport(Transport):
    def __init__(self):
        super().__init__()
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)


@pytest.fixture
async def sdk_app(tmp_path):
    app = create_app(
        Settings(
            LITE_DATA_DIR=tmp_path,
            SERVER_ROLE="api",
            ENABLE_USER_REGISTRATION=True,
            STORE_PER_ISSUE_HOURLY=1,
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        credentials = {"email": "sdk@example.org", "password": "sdk-test-password"}
        (await client.post("/api/0/auth/register/", json=credentials)).raise_for_status()
        login = (
            (await client.post("/api/0/auth/login/", json=credentials)).raise_for_status().json()
        )
        client.headers["Authorization"] = f"Bearer {login['token']}"
        (
            await client.post("/api/0/organizations/", json={"name": "Test", "slug": "test"})
        ).raise_for_status()
        created = (
            (
                await client.post(
                    "/api/0/organizations/test/projects/", json={"name": "App", "slug": "app"}
                )
            )
            .raise_for_status()
            .json()
        )
        dsn = created["keys"][0]["dsn"]["public"]
        buffer = await app.state.container.get(EventBuffer)
        worker = await app.state.container.get(IngestPipelineService)
        yield client, dsn, buffer, worker


async def submit(client, dsn, body, *, compressed=False):
    return (
        (
            await client.post(
                f"/api{urlsplit(dsn).path}/envelope/",
                content=compress(body) if compressed else body,
                headers={"Content-Encoding": "gzip"} if compressed else {},
            )
        )
        .raise_for_status()
        .json()
    )


async def read(client, path, **params):
    return (await client.get(path, params=params)).raise_for_status().json()


async def process_delivery(buffer, worker, *, retry=False):
    count = (await buffer.stats())["length"]
    batch = await buffer.take(count, 100)
    assert len(batch) == count > 0
    if retry:
        # A previous worker committed but did not ACK. Pass the same pending delivery
        # through production processing again, including its commit and ACK path.
        await worker.persist_batch(batch)
        assert (await buffer.stats())["pending"] == count
    await worker.process(batch)
    stats = await buffer.stats()
    assert stats["length"] == stats["pending"] == stats["dead"] == 0
    return batch


def python_sdk_data():
    transport = CaptureTransport()
    with (
        sentry_sdk.isolation_scope() as scope,
        sentry_sdk.Client(
            transport=transport,
            default_integrations=False,
            traces_sample_rate=1.0,
            release=RELEASE,
            environment="testing",
        ) as sdk,
    ):
        scope.set_client(sdk)
        with (
            sentry_sdk.start_span(name="checkout") as root,
            sentry_sdk.start_span(name="submit order") as child,
        ):
            for _ in range(2):
                logger.warning("checkout log", attributes={"attempt": 2})
            metrics.count("checkout.orders", 2)
            metrics.gauge("checkout.queue", 3)
            metrics.distribution("checkout.elapsed", 12.5, unit="millisecond")
            with sentry_sdk.new_scope() as event_scope:
                event_scope.add_attachment(bytes=b"sample\x00\n", filename="example.bin")
                first = sentry_sdk.capture_message("checkout failed", level="error")
            second = sentry_sdk.capture_message("checkout failed", level="error")
        check = capture_checkin(monitor_slug="checkout-job", status="in_progress")
        capture_checkin(check_in_id=check, monitor_slug="checkout-job", status="ok", duration=1.25)
        session = Session(did="checkout-user", release=RELEASE, environment="testing")
        sdk.capture_session(session)
        session.update(status="crashed", errors=2)
        sdk.capture_session(session)
        sdk.capture_session(Session(release=RELEASE, session_mode="request"))
        sdk.flush()

    return transport.envelopes, (first, second, check, root.trace_id, child.span_id)


async def test_real_python_sdk_from_http_to_api_with_redelivery(sdk_app):
    client, dsn, buffer, worker = sdk_app
    envelopes, (first, second, check, trace_id, child_span_id) = python_sdk_data()
    for captured in envelopes:
        captured.headers["dsn"] = dsn
        raw = captured.serialize()
        await submit(client, dsn, raw, compressed=True)
        if captured.headers.get("event_id") == first:
            count = (await buffer.stats())["length"]
            assert (await submit(client, dsn, raw))["id"] == first
            assert (await buffer.stats())["length"] == count
    batch = await process_delivery(buffer, worker, retry=True)
    assert {entry.type for entry in batch} == {
        "event",
        "attachment",
        "log",
        "span",
        "trace_metric",
        "check_in",
        "session",
        "sessions",
    }

    [issue] = await read(client, "/api/0/organizations/test/issues/")
    assert issue["count"] == "2"
    event = await read(client, f"{PROJECT}/events/{first}/")
    assert event["message"] == "checkout failed" and event["sdk"]["name"] == "sentry.python"
    assert (await client.get(f"{PROJECT}/events/{second}/")).status_code == 404
    attachments = f"{PROJECT}/events/{first}/attachments"
    [attachment] = await read(client, f"{attachments}/")
    assert attachment["name"] == "example.bin"
    file = (await client.get(f"{attachments}/{attachment['id']}/")).raise_for_status()
    assert file.content == b"sample\x00\n"

    trace = await read(client, f"{PROJECT}/traces/{trace_id}/")
    [transaction] = trace["transactions"]
    [child] = transaction["spans"]
    assert (transaction["name"], child["description"], child["span_id"]) == (
        "checkout",
        "submit order",
        child_span_id,
    )
    assert child["parent_span_id"] == transaction["span_id"]
    logs = await read(client, f"{PROJECT}/logs/", trace_id=trace_id)
    assert len(logs) == 2 and len({row["id"] for row in logs}) == 2
    for log in logs:
        assert (log["body"], log["level"], log["spanId"]) == ("checkout log", "warn", child_span_id)
        assert log["attributes"]["attempt"] == {"type": "integer", "value": 2}

    points = await read(client, f"{PROJECT}/metrics/")
    assert sorted((row["name"], row["metric_type"], row["value"]) for row in points) == [
        ("checkout.elapsed", "distribution", 12.5),
        ("checkout.orders", "counter", 2),
        ("checkout.queue", "gauge", 3),
    ]
    [check_in] = await read(
        client,
        "/api/0/organizations/test/monitors/checkout-job/checks/",
        project="app",
        kind="cron",
    )
    assert (UUID(check_in["id"]).hex, check_in["status"], check_in["durationMs"]) == (
        check,
        "ok",
        1250,
    )
    release = await read(client, f"/api/0/organizations/test/releases/{RELEASE}/", project="app")
    assert release["health"] == {
        "sessions": 1,
        "users": 1,
        "errors": 2,
        "aggregateSessions": 1,
        "aggregateCrashed": 0,
        "crashFreeSessions": 0.0,
        "crashFreeUsers": 0.0,
    }


async def test_wire_compatibility_from_http_to_api(sdk_app):
    client, dsn, buffer, worker = sdk_app
    url = urlsplit(dsn)
    params = {"sentry_key": url.username}
    event_id = uuid4().hex
    stored = (
        (
            await client.post(
                f"/api{url.path}/store/",
                params=params,
                json={
                    "event_id": event_id,
                    "message": "Legacy JSON error",
                },
            )
        )
        .raise_for_status()
        .json()
    )
    assert stored["id"] == event_id
    security = (
        (
            await client.post(
                f"/api{url.path}/security/",
                params=params,
                json={
                    "csp-report": {
                        "effective-directive": "script-src",
                        "document-uri": "https://example.invalid/private",
                    },
                },
            )
        )
        .raise_for_status()
        .json()["id"]
    )
    await submit(
        client,
        dsn,
        envelope(
            dsn,
            ("user_report", legacy_feedback(event_id)),
            event_id=event_id,
        ),
    )
    ts = datetime.now(UTC).timestamp()
    transaction_id, replay_id = uuid4().hex, uuid4().hex
    root = "0123456789abcdef"
    await submit(
        client,
        dsn,
        envelope(
            dsn,
            (
                "transaction",
                {
                    "event_id": transaction_id,
                    "transaction": "Checkout transaction",
                    "type": "transaction",
                    "start_timestamp": ts - 1,
                    "timestamp": ts,
                    "contexts": {
                        "trace": {"trace_id": uuid4().hex, "span_id": root, "op": "http.server"}
                    },
                },
            ),
            event_id=transaction_id,
        ),
    )
    profile = legacy_profile(transaction_id)
    profile_id = profile["event_id"]
    await submit(client, dsn, envelope(dsn, ("profile", profile), event_id=profile_id))
    # Browser SDK framing: one envelope with replay metadata and a binary recording.
    await submit(
        client,
        dsn,
        envelope(
            dsn,
            ("replay_event", {"replay_id": replay_id, "segment_id": 0, "timestamp": ts}),
            ("replay_recording", replay_recording(int(ts * 1000))),
            event_id=replay_id,
        ),
    )
    await submit(
        client,
        dsn,
        envelope(
            dsn,
            (
                "replay_recording",
                {
                    "replay_id": replay_id,
                    "segment_id": 1,
                    "events": [
                        {
                            "type": 4,
                            "timestamp": int(ts * 1000) + 10,
                            "data": {"width": 800, "height": 600},
                        }
                    ],
                },
            ),
            event_id=replay_id,
        ),
    )
    chunk_id, profiler_id = uuid4().hex, uuid4().hex
    chunk = envelope(
        dsn,
        (
            "profile_chunk",
            {
                "version": "2",
                "chunk_id": chunk_id,
                "profiler_id": profiler_id,
                "platform": "python",
                "profile": {
                    "frames": [{"function": "fixture_checkout"}],
                    "stacks": [[0]],
                    "samples": [{"timestamp": ts, "stack_id": 0, "thread_id": "1"}],
                },
            },
        ),
    )
    # SDK continuous chunks have no envelope event ID; independent retransmissions
    # must collapse by SDK profiler/chunk IDs, not the generated envelope ID.
    a = await submit(client, dsn, chunk)
    b = await submit(client, dsn, chunk)
    assert a["id"] != b["id"]
    await process_delivery(buffer, worker, retry=True)

    event = await read(client, f"{PROJECT}/events/{event_id}/")
    assert event["message"] == "Legacy JSON error"
    [feedback] = await read(client, f"/api/0/issues/{event['groupID']}/user-reports/")
    assert UUID(feedback["eventId"]).hex == event_id and feedback["comments"] == "Checkout feedback"
    csp = await read(client, f"{PROJECT}/events/{security}/")
    assert csp["message"] == "Content Security Policy violation: script-src"
    assert "example.invalid" not in json.dumps(csp)

    transaction = await read(client, f"{PROJECT}/transactions/{transaction_id}/")
    assert (transaction["name"], transaction["span_id"]) == ("Checkout transaction", root)
    rows = await read(client, f"{PROJECT}/profiles/")
    assert len(rows) == 2
    classic = await read(client, f"{PROJECT}/profiles/{profile_id}/")
    assert UUID(classic["transaction_id"]).hex == transaction_id
    assert classic["payload"]["profile"]["frames"][0]["function"] == "fixture_checkout"
    [summary] = [row for row in rows if row["chunk_id"]]
    continuous = await read(client, f"{PROJECT}/profiles/{summary['id']}/")
    assert UUID(continuous["chunk_id"]).hex == chunk_id
    assert UUID(continuous["profiler_id"]).hex == profiler_id
    assert continuous["payload"]["profile"]["stacks"] == [[0]]

    [list_item] = await read(client, f"{PROJECT}/replays/")
    assert UUID(list_item["replay_id"]).hex == replay_id and list_item["segment_count"] == 2
    replay = await read(client, f"{PROJECT}/replays/{replay_id}/")
    assert {(row["segment_id"], row["kind"]) for row in replay["segments"]} == {
        (0, "event"),
        (0, "recording"),
        (1, "recording"),
    }
    [recording] = [
        row for row in replay["segments"] if row["kind"] == "recording" and row["segment_id"] == 0
    ]
    meta, snapshot = recording["payload"]["events"]
    assert meta["type"] == 4 and snapshot["type"] == 2 and snapshot["data"]["node"]["id"] == 1
