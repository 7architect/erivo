import os

import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient

sentry_sdk.init(dsn=os.environ["SENTRY_DSN"], environment="testing", traces_sample_rate=1.0)
app = FastAPI()


@app.get("/test")
def test_checkout() -> str | None:
    sentry_sdk.set_tag("component", "checkout")
    sentry_sdk.add_breadcrumb(category="checkout", message="Submitting order")
    try:
        raise ValueError("FastAPI example")
    except ValueError:
        return sentry_sdk.capture_exception()


if __name__ == "__main__":
    with TestClient(app) as client:
        event_id = client.get("/test").raise_for_status().json()
        sentry_sdk.flush(timeout=5)
        if not event_id:
            raise RuntimeError("SDK did not queue the event")
        import sys

        sys.stdout.write(event_id)
