"""Run with python -m unittest discover -s tests -p unit.py on Linux."""

import os
import signal
import unittest
from unittest.mock import patch

from assistant import Workspace
from checks import probe, verify
from runner import TEST_PATH, check_files, run
from smoke import BASE, FIX, TEST, task


class WorkspaceTests(unittest.TestCase):
    def test_analysis_is_read_only(self):
        workspace = Workspace({**task, "mode": "analyze"})
        self.assertEqual(
            {func.__name__ for func, _ in workspace.tools()},
            {"read_source", "search_code", "compare_release"},
        )
        self.assertEqual(workspace.read_source("calc.py", 2, "target"), "    return value + 2")
        self.assertEqual(workspace.search_code("twice")[0][:2], ["calc.py", 1])
        with self.assertRaises(ValueError):
            workspace.apply_patch("calc.py", BASE, FIX)
        self.assertFalse(workspace.changes())

    def test_only_unambiguous_edits(self):
        workspace = Workspace(task)
        with self.assertRaises(ValueError):
            workspace.apply_patch("extra.py", "", BASE)
        with self.assertRaises(ValueError):
            workspace.apply_patch("calc.py", "value", "x")
        workspace.apply_patch("calc.py", "+", "*")
        self.assertIn("+    return value * 2", workspace.compare_release("calc.py"))
        self.assertEqual(workspace.changes(), {"calc.py": FIX})

    def test_static_suggestion_only_edits_existing_files(self):
        workspace = Workspace(
            {**task, "mode": "suggest", "verification": "static", "files": {"app.js": "old"}}
        )
        workspace.apply_patch("app.js", "old", "new")
        with self.assertRaises(ValueError):
            workspace.apply_patch(TEST_PATH, "", TEST)
        self.assertEqual(workspace.changes(), {"app.js": "new"})

    def test_bad_paths(self):
        for path in ("", ".git/secret", "/etc/passwd", "./file", "x/../y", "x//y", "a\\b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_files({path: "text"})

    def test_reject_unencrypted_gateway(self):
        env = {
            "ERIVO_PHASE": "checks",
            "ERIVO_RUN_ID": "1",
            "ERIVO_EXECUTION_ID": "00000000-0000-0000-0000-000000000001",
            "ERIVO_EXECUTION_TOKEN": "demo",
            "ERIVO_GATEWAY_URL": "http://invalid.local",
        }
        with patch.dict(os.environ, env), self.assertRaises(ValueError):
            run("checks")


class VerificationTests(unittest.TestCase):
    def test_red_to_green(self):
        changes = {"calc.py": FIX, TEST_PATH: TEST}
        self.assertTrue(verify(task["files"], changes)[0])
        self.assertFalse(verify({"calc.py": FIX}, changes)[0])
        self.assertFalse(verify(task["files"], {**changes, "calc.py": BASE})[0])

    def test_failing_import_is_not_proof(self):
        self.assertFalse(verify(task["files"], {TEST_PATH: "import absent_123", "calc.py": FIX})[0])

    def test_early_exit_is_not_success(self):
        self.assertFalse(
            verify(task["files"], {TEST_PATH: TEST, "calc.py": "import sys; sys.exit(0)"})[0]
        )

    def test_network_blocked(self):
        self.assertEqual(probe({TEST_PATH: "import socket; socket.socket()"}), -signal.SIGSYS)

    def test_cannot_write_files(self):
        self.assertEqual(probe({TEST_PATH: "open('new_file', 'w')"}), -signal.SIGSYS)

    def test_secret_not_inherited(self):
        with patch.dict(os.environ, {"ERIVO_EXECUTION_TOKEN": "fake"}):
            source = "import os\nif 'ERIVO_EXECUTION_TOKEN' in os.environ: raise RuntimeError\n"
            self.assertTrue(verify(task["files"], {TEST_PATH: source + TEST, "calc.py": FIX})[0])
