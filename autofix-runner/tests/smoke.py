# ruff: noqa: S101, S603, S607, S108
"""Run both Docker images against a loopback HTTPS gateway. No provider keys needed."""

import json
import os
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

BASE = "def twice(value):\n    return value + 2\n"
FIX = BASE.replace("+", "*")
TEST = """import unittest
from calc import twice

class Regression(unittest.TestCase):
    def test_twice(self):
        self.assertEqual(twice(3), 6)
"""
TEST_PATH = "tests/test_erivo_regression.py"
task = {
    "base_sha": "f" * 40,
    "mode": "draft_pr",
    "verification": "runner",
    "context": {"error": "wrong calculation"},
    "files": {"calc.py": BASE},
    "release_files": {"calc.py": BASE},
    "model": "gpt-4.1-mini",
    "provider": "openai",
}
results = []


class Gateway(BaseHTTPRequestHandler):
    def reply(self, response):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(response).encode())

    def do_GET(self):
        if not self.path.endswith("/input"):
            self.send_error(404)
            return
        assert self.path == f"/7/{task['execution_id']}/input"
        assert self.headers["Authorization"] == "Bearer test-only"
        self.reply(task)

    def do_POST(self):
        if not self.path.endswith(("chat/completions", "/result")):
            self.send_error(404)
            return
        assert self.headers["Authorization"] == "Bearer test-only"
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == f"/7/{task['execution_id']}/result":
            results.append(data)
            self.reply({})
            return
        assert self.path == f"/7/{task['execution_id']}/v1/chat/completions"
        assert not data.get("stream")
        assert {f["function"]["name"] for f in data["tools"]} == {
            "read_source",
            "search_code",
            "compare_release",
            "apply_patch",
        }
        calls = [
            {"path": "calc.py", "old": BASE, "new": FIX},
            {"path": TEST_PATH, "old": "", "new": TEST},
        ]
        index = sum(msg["role"] == "tool" for msg in data["messages"])
        answer = {"role": "assistant", "content": "Replaced addition with multiplication."}
        if index < len(calls):
            answer = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "type": "function",
                        "id": f"call_{index}",
                        "function": {"name": "apply_patch", "arguments": json.dumps(calls[index])},
                    }
                ],
            }
        self.reply(
            {
                "object": "chat.completion",
                "id": "test",
                "created": 123,
                "model": task["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": answer,
                        "finish_reason": "tool_calls" if "tool_calls" in answer else "stop",
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            }
        )


def smoke():
    with tempfile.TemporaryDirectory() as root:
        cert = Path(root) / "tls.crt"
        key = Path(root) / "tls.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-days",
                "1",
                "-keyout",
                key,
                "-out",
                cert,
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        cert.chmod(0o644)
        with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            for phase, image in (
                ("agent", os.getenv("AGENT_IMAGE", "erivo-agent:hermes")),
                ("checks", os.getenv("CHECKS_IMAGE", "erivo-checks:python-313")),
            ):
                task["execution_id"] = str(uuid4())
                subprocess.run(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "--read-only",
                        "--tmpfs",
                        "/tmp",
                        "--network=host",
                        "--cap-drop=ALL",
                        "--security-opt=no-new-privileges",
                        "-e",
                        f"ERIVO_GATEWAY_URL=https://127.0.0.1:{server.server_port}",
                        "-e",
                        "ERIVO_EXECUTION_TOKEN=test-only",
                        "-e",
                        f"ERIVO_PHASE={phase}",
                        "-e",
                        f"ERIVO_EXECUTION_ID={task['execution_id']}",
                        "-e",
                        "ERIVO_RUN_ID=7",
                        "-v",
                        f"{cert}:/etc/ssl/certs/ca-certificates.crt:ro",
                        image,
                    ],
                    check=True,
                    timeout=90,
                )
                result = results[-1]
                assert result["execution_id"] == task["execution_id"]
                if phase == "agent":
                    assert result["changes"] == {TEST_PATH: TEST, "calc.py": FIX}, result
                    task["changes"] = result["changes"]
                else:
                    assert result["verified"], result
            server.shutdown()


if __name__ == "__main__":
    smoke()
