import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BIN = EXAMPLES / "node_modules" / ".bin"
RELEASE = "checkout@1"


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


def event(client: httpx.Client, event_id: str) -> dict:
    key = UUID(event_id).hex
    for _ in range(100):
        response = client.get(f"/api/0/projects/test/app/events/{key}/")
        if response.status_code != 404:
            payload = response.raise_for_status().json()
            assert payload["eventID"] == key
            assert payload["environment"] == "testing"
            assert payload["exception"]["values"][0]["stacktrace"]["frames"]
            print(payload["sdk"]["name"], payload["sdk"]["version"], payload["title"])
            return payload
        time.sleep(0.1)
    raise TimeoutError(f"Event {key} never reached the project API")


def main() -> None:
    with TemporaryDirectory() as tmp, local_server(Path(tmp)) as client:
        dsn = register(client)
        env = dict(os.environ, SENTRY_DSN=dsn)
        sources = Path(tmp) / "react"
        app = browser_bundle(sources, "react/app.tsx")
        upload(client, sources)
        error = event(client, run("node", "real-browser.mjs", app, env=env))
        assert error["release"] == RELEASE
        frames = error["exception"]["values"][0]["stacktrace"]["frames"]
        assert any(
            frame.get("filename", "").endswith("app.tsx")
            and "Order failed" in frame.get("context_line", "")
            for frame in frames
        ), [frame["filename"] for frame in frames]
        browser = browser_bundle(Path(tmp) / "browser", "javascript-browser/app.js")
        event(client, run("node", "real-browser.mjs", browser, env=env))
        event(client, run("node", "node-express/app.mjs", env=env))
        event(client, run(sys.executable, "python-fastapi/app.py", env=env))


if __name__ == "__main__":
    main()
