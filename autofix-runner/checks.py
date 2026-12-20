"""Verification controller. Never imports the supplied Python code in this process."""

import ctypes
import subprocess
import sys
import tempfile
from pathlib import Path

from runner import TEST_PATH, check_files

PROBE = Path(__file__).with_name("probe.py").resolve()


def probe(files):
    check_files(files)
    with tempfile.TemporaryDirectory() as root:
        for name, text in files.items():
            target = Path(root) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        try:
            result = subprocess.run(  # noqa: S603 - trusted interpreter and immutable probe
                [sys.executable, "-I", "-B", "-S", PROBE],
                cwd=root,
                env={"HOME": root},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return None
        return result.returncode


def verify(files, changes):
    if (
        TEST_PATH in files
        or TEST_PATH not in changes
        or not 2 <= len(changes) <= 5
        or any(
            name not in files or not name.endswith(".py") for name in changes if name != TEST_PATH
        )
    ):
        return False, "Invalid Python patch"
    # PR_SET_DUMPABLE=0 blocks child access to the parent's /proc/<pid>/environ.
    if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) != 0:
        raise OSError("could not protect parent process")
    if probe({**files, TEST_PATH: changes[TEST_PATH]}) != 10:
        return False, "Regression test did not reproduce an assertion failure"
    if probe({**files, **changes}) != 11:
        return False, "Patched snapshot did not pass verification"
    return True, "Regression confirmed before and fixed after the patch"
