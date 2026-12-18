import json
import os
import sys

import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sentry_sdk import logger
from sentry_sdk.crons import capture_checkin

sentry_sdk.init(dsn=os.environ["SENTRY_DSN"], environment="testing", traces_sample_rate=1.0)
app = FastAPI()


@app.get("/test")
def test_checkout() -> dict[str, str | None]:
    sentry_sdk.set_tag("component", "checkout")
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


if __name__ == "__main__":
    with TestClient(app) as client:
        telemetry = client.get("/test").raise_for_status().json()
    check_in_id = capture_checkin(monitor_slug="fastapi-checkout", status="ok", duration=1.25)
    sentry_sdk.flush(timeout=5)
    if not telemetry["event_id"] or not check_in_id:
        raise RuntimeError("SDK did not queue the error or check-in")
    sys.stdout.write(json.dumps({**telemetry, "check_in_id": check_in_id}))
