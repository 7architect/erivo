import json
import os
import sys
from time import perf_counter
from urllib.parse import urlsplit

import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sentry_sdk import logger, metrics
from sentry_sdk.crons import capture_checkin
from sentry_sdk.profiler import start_profiler, stop_profiler
from sentry_sdk.session import Session

RELEASE = "fastapi-checkout@1"
dsn = os.environ["SENTRY_DSN"]
if urlsplit(dsn).hostname != "127.0.0.1":
    raise SystemExit("The SDK example requires a loopback DSN")
sentry_sdk.init(
    dsn=dsn,
    environment="testing",
    release=RELEASE,
    traces_sample_rate=1.0,
    profile_session_sample_rate=1.0,
    auto_session_tracking=False,
)
app = FastAPI()


@app.get("/test")
def test_checkout() -> dict[str, str | None]:
    sentry_sdk.set_tag("component", "checkout")
    sentry_sdk.get_isolation_scope().add_attachment(
        bytes=b"example checkout\x00\n", filename="checkout.txt"
    )
    sentry_sdk.add_breadcrumb(category="checkout", message="Submitting order")
    with (
        sentry_sdk.start_span(
            name="fastapi.checkout", attributes={"sentry.op": "checkout"}, parent_span=None
        ) as root,
        sentry_sdk.start_span(
            name="submit order", attributes={"sentry.op": "checkout.submit"}
        ) as child,
    ):
        logger.info("FastAPI checkout started", attributes={"attempt": 1})
        logger.warning("FastAPI checkout failed", attributes={"attempt": 2})
        metrics.count("checkout.orders", 2)
        metrics.gauge("checkout.queue", 3)
        metrics.distribution("checkout.elapsed", 12.5, unit="millisecond")
        try:
            raise ValueError("FastAPI example")
        except ValueError:
            event_id = sentry_sdk.capture_exception()
        return {
            "event_id": event_id,
            "trace_id": root.trace_id,
            "root_span_id": root.span_id,
            "child_span_id": child.span_id,
        }


def profile_checkout() -> None:
    # Keep a named frame active for several samples in the real CPU profiler.
    deadline = perf_counter() + 0.25
    while perf_counter() < deadline:
        sum(range(10_000))


if __name__ == "__main__":
    with TestClient(app) as client:
        telemetry = client.get("/test").raise_for_status().json()
    check_in_id = capture_checkin(monitor_slug="fastapi-checkout", status="in_progress")
    capture_checkin(
        check_in_id=check_in_id, monitor_slug="fastapi-checkout", status="ok", duration=1.25
    )
    sdk = sentry_sdk.get_client()
    session = Session(did="checkout-user", release=RELEASE, environment="testing")
    sdk.capture_session(session)
    session.update(status="crashed", errors=2, duration=0.25)
    sdk.capture_session(session)
    sdk.capture_session(Session(release=RELEASE, environment="testing", session_mode="request"))
    start_profiler()
    try:
        profile_checkout()
    finally:
        stop_profiler()
    sentry_sdk.flush(timeout=5)
    if not telemetry["event_id"] or not check_in_id:
        raise RuntimeError("SDK did not queue the error or check-in")
    sys.stdout.write(json.dumps({**telemetry, "check_in_id": check_in_id}))
