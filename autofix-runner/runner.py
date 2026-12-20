"""One-shot gateway protocol shared by the agent and the isolated checks image."""

import json
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import PurePosixPath
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

TEST_PATH = "tests/test_erivo_regression.py"
MAX_INPUT = 16 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check_files(files):
    if not isinstance(files, dict) or len(files) > 100:
        raise ValueError("invalid snapshot")
    for name, content in files.items():
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or str(path) != name
            or any(part.startswith(".") for part in path.parts)
            or not path.parts
            or "\\" in name
            or "\x00" in name
            or not isinstance(content, str)
            or "\x00" in content
        ):
            raise ValueError("invalid file")


def run(phase):
    if os.environ["ERIVO_PHASE"] != phase or phase not in ("agent", "checks"):
        raise ValueError("wrong image")
    run_id = int(os.environ["ERIVO_RUN_ID"])
    execution_id = str(UUID(os.environ["ERIVO_EXECUTION_ID"]))
    token = os.environ.pop("ERIVO_EXECUTION_TOKEN")
    url = os.environ["ERIVO_GATEWAY_URL"].rstrip("/")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.query
        or parts.fragment
    ):
        raise ValueError("invalid gateway")
    endpoint = f"{url}/{run_id}/{execution_id}"
    opener = build_opener(ProxyHandler({}), NoRedirect())
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    with opener.open(Request(f"{endpoint}/input", headers=headers), timeout=30) as response:  # noqa: S310
        body = response.read(MAX_INPUT + 1)
    if len(body) > MAX_INPUT:
        raise ValueError("oversize input")
    task = json.loads(body)
    if task["execution_id"] != execution_id or not re.fullmatch("[0-9a-f]{40}", task["base_sha"]):
        raise ValueError("invalid task")
    check_files(task["files"])
    if phase == "agent":
        from assistant import investigate

        check_files(task["release_files"])
        # Hermes logs may contain provider error bodies and source fragments.
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            summary, changes = investigate(task, endpoint, token)
        verified = False
    else:
        from checks import verify

        check_files(task["changes"])
        verified, summary = verify(task["files"], task["changes"])
        changes = {}
    result = {
        "execution_id": execution_id,
        "base_sha": task["base_sha"],
        "verified": verified,
        "changes": changes,
        "summary": summary[:2000],
    }
    req = Request(  # noqa: S310
        f"{endpoint}/result", data=json.dumps(result, ensure_ascii=False).encode(), headers=headers
    )
    with opener.open(req, timeout=30):
        pass


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except Exception as error:
        # Do not include upstream diagnostics, authorization headers or source in Pod logs.
        sys.exit(f"AutoFix runner failed ({type(error).__name__})")
