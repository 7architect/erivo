import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

import httpx

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BIN = EXAMPLES / "node_modules" / ".bin"
RELEASE = "checkout@1"
PROJECT = "/api/0/projects/test/app"


@contextmanager
def local_server(directory: Path) -> Iterator[httpx.Client]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = dict(
        os.environ,
        DATABASE_URL=f"sqlite+aiosqlite:///{directory}/db.sqlite",
        FILE_STORAGE_PATH=str(directory),
        SERVER_ROLE="all",
        ENABLE_USER_REGISTRATION="true",
        HOST="127.0.0.1",
        PORT=str(port),
        PUBLIC_URL=url,
        VALKEY_URL="",
        SECRET_KEY=secrets.token_urlsafe(32),
    )
    process = subprocess.Popen([sys.executable, "-m", "erivo", "run"], env=env)
    try:
        with httpx.Client(base_url=url, trust_env=False, timeout=10) as client:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError("Erivo exited before becoming ready")
                try:
                    if client.get("/health/ready").is_success:
                        yield client
                        return
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            raise TimeoutError("Erivo Lite failed to start")
    finally:
        process.terminate()
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def register(client: httpx.Client) -> str:
    credentials = {"email": "sdk@example.org", "password": secrets.token_urlsafe(20)}
    client.post("/api/0/auth/register/", json=credentials).raise_for_status()
    login = client.post("/api/0/auth/login/", json=credentials).raise_for_status()
    client.headers["Authorization"] = "Bearer " + login.json()["token"]
    client.post("/api/0/organizations/", json={"name": "Test", "slug": "test"}).raise_for_status()
    response = client.post(
        "/api/0/organizations/test/projects/", json={"name": "App", "slug": "app"}
    )
    return response.raise_for_status().json()["keys"][0]["dsn"]["public"]


def run(*args: str | Path, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        args, cwd=EXAMPLES, env=env, check=True, timeout=90, stdout=subprocess.PIPE, text=True
    )
    return result.stdout.strip()


def browser_bundle(directory: Path, source: str) -> Path:
    bundle = directory / "app.js"
    run(
        BIN / "esbuild",
        source,
        "--bundle",
        "--jsx=automatic",
        "--minify",
        "--sourcemap",
        f"--outfile={bundle}",
    )
    return bundle


def upload(client: httpx.Client, directory: Path) -> None:
    token = (
        client.post(
            "/api/0/auth/tokens/",
            json={"name": "CI", "scopes": ["org:read", "project:read", "project:releases"]},
        )
        .raise_for_status()
        .json()["token"]
    )
    env = dict(
        os.environ,
        SENTRY_URL=str(client.base_url),
        SENTRY_AUTH_TOKEN=token,
        SENTRY_ORG="test",
        SENTRY_PROJECT="app",
        SENTRY_DISABLE_UPDATE_CHECK="true",
        SENTRY_ALLOW_FAILURE="false",
        SENTRY_LOAD_DOTENV="0",
        SENTRY_DISABLE_TELEMETRY="true",
    )
    cli = BIN / "sentry-cli"
    run(cli, "releases", "new", RELEASE, env=env)
    run(cli, "sourcemaps", "inject", directory, env=env)
    run(cli, "sourcemaps", "upload", "--release", RELEASE, "--wait", directory, env=env)
    run(cli, "releases", "finalize", RELEASE, env=env)
    release = client.get(f"/api/0/organizations/test/releases/{RELEASE}/").raise_for_status().json()
    assert release["dateReleased"] and release["projects"][0]["slug"] == "app"


def wait_for_json(
    client: httpx.Client,
    path: str,
    *,
    params: dict[str, str] | None = None,
    ready: Callable[[Any], bool] = bool,
) -> Any:
    deadline = time.monotonic() + 15
    while True:
        response = client.get(path, params=params)
        if response.status_code != 404:
            payload = response.raise_for_status().json()
            if ready(payload):
                return payload
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"No matching SDK data at {response.request.url}: {response.text[:600]}"
            )
        time.sleep(0.1)


def event(client: httpx.Client, event_id: str, message: str, sdk: str) -> dict[str, Any]:
    key = UUID(event_id).hex
    payload = wait_for_json(client, f"{PROJECT}/events/{key}/")
    assert payload["eventID"] == key
    assert payload["environment"] == "testing"
    exception = payload["exception"]["values"][0]
    assert exception["value"] == message, exception
    assert exception["stacktrace"]["frames"], exception
    assert payload["sdk"]["name"] == sdk, payload["sdk"]
    assert payload["sdk"]["version"]
    print(sdk, payload["sdk"]["version"], payload["title"])
    return payload


def logs(client: httpx.Client, runtime: str, ids: dict[str, str]) -> None:
    expected = {
        f"{runtime} checkout started": ("info", 1),
        f"{runtime} checkout failed": ("warn", 2),
    }
    params = {"query": f"{runtime} checkout", "trace_id": ids["trace_id"]}
    rows = wait_for_json(
        client,
        f"{PROJECT}/logs/",
        params=params,
        ready=lambda rows: expected.keys() <= {row["body"] for row in rows},
    )
    assert len(rows) == len(expected), rows
    for row in rows:
        level, attempt = expected[row["body"]]
        assert row["level"] == level, row
        assert row["attributes"]["attempt"] == {"type": "integer", "value": attempt}, row
        assert UUID(row["traceId"]) == UUID(ids["trace_id"]), row
        if runtime == "Express":
            # The JS SDK carries the active span ID as an envelope log attribute.
            span_id = row["attributes"]["sentry.trace.parent_span_id"]["value"]
        else:
            span_id = row["spanId"]
        assert span_id == ids["child_span_id"], row


def transaction(client: httpx.Client, ids: dict[str, str]) -> None:
    key = UUID(ids["transaction_id"])
    row = wait_for_json(client, f"{PROJECT}/transactions/{key}/")
    assert UUID(row["id"]) == key, row
    assert row["environment"] == "testing", row
    checkout_spans(row, ids, "express.checkout")


def streamed_spans(client: httpx.Client, ids: dict[str, str]) -> None:
    trace_id = UUID(ids["trace_id"])
    payload = wait_for_json(
        client,
        f"{PROJECT}/traces/{trace_id}/",
        ready=lambda trace: any(
            row["span_id"] == ids["root_span_id"]
            and any(span["span_id"] == ids["child_span_id"] for span in row["spans"])
            for row in trace["transactions"]
        ),
    )
    assert UUID(payload["trace_id"]) == trace_id, payload
    root = next(row for row in payload["transactions"] if row["span_id"] == ids["root_span_id"])
    checkout_spans(root, ids, "fastapi.checkout")


def checkout_spans(row: dict[str, Any], ids: dict[str, str], name: str) -> None:
    assert row["name"] == name and row["op"] == "checkout", row
    assert UUID(row["trace_id"]) == UUID(ids["trace_id"]), row
    assert row["span_id"] == ids["root_span_id"], row
    spans = {span["span_id"]: span for span in row["spans"]}
    assert ids["child_span_id"] in spans, row
    child = spans[ids["child_span_id"]]
    assert child["description"] == "submit order" and child["op"] == "checkout.submit", child
    assert child["parent_span_id"] == row["span_id"], child
    assert UUID(child["trace_id"]) == UUID(row["trace_id"]), child


def check_in(client: httpx.Client, slug: str, check_in_id: str) -> None:
    key = UUID(check_in_id)
    rows = wait_for_json(
        client,
        f"/api/0/organizations/test/monitors/{slug}/checks/",
        params={"project": "app", "kind": "cron"},
        ready=lambda rows: any(UUID(row["id"]) == key for row in rows),
    )
    row = next(row for row in rows if UUID(row["id"]) == key)
    assert row["monitorSlug"] == slug and row["status"] == "ok", row
    assert row["durationMs"] == 1250, row


def main() -> None:
    with TemporaryDirectory() as tmp, local_server(Path(tmp)) as client:
        dsn = register(client)
        env = dict(os.environ, SENTRY_DSN=dsn)
        sources = Path(tmp) / "react"
        app = browser_bundle(sources, "react/app.tsx")
        upload(client, sources)
        error = event(
            client,
            run("node", "real-browser.mjs", app, env=env),
            "Order failed",
            "sentry.javascript.react",
        )
        assert error["release"] == RELEASE
        frames = error["exception"]["values"][0]["stacktrace"]["frames"]
        assert any(
            frame.get("filename", "").endswith("app.tsx")
            and "Order failed" in frame.get("context_line", "")
            for frame in frames
        ), [frame["filename"] for frame in frames]
        browser = browser_bundle(Path(tmp) / "browser", "javascript-browser/app.js")
        event(
            client,
            run("node", "real-browser.mjs", browser, env=env),
            "Browser example",
            "sentry.javascript.browser",
        )
        node = json.loads(run("node", "node-express/app.mjs", env=env))
        event(client, node["event_id"], "Express example", "sentry.javascript.node")
        transaction(client, node)
        logs(client, "Express", node)
        check_in(client, "express-checkout", node["check_in_id"])

        python = json.loads(run(sys.executable, "python-fastapi/app.py", env=env))
        event(client, python["event_id"], "FastAPI example", "sentry.python.fastapi")
        streamed_spans(client, python)
        logs(client, "FastAPI", python)
        check_in(client, "fastapi-checkout", python["check_in_id"])


if __name__ == "__main__":
    main()
