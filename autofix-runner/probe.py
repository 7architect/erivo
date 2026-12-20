"""Disposable Linux subprocess. Install restrictions before importing any snapshot code."""

import ctypes
import os
import resource
import sys
import unittest
from pathlib import Path


def restrict():
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (384 << 20, 384 << 20))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    # The allowlist excludes network operations, process creation, execution, signals,
    # ptrace and io_uring. Fail closed on any configuration error.
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x80000000)  # SCMP_ACT_KILL_PROCESS
    if not ctx:
        raise RuntimeError("seccomp_init")
    allowed = [
        "read",
        "readv",
        "pread64",
        "close",
        "lseek",
        "fstat",
        "newfstatat",
        "statx",
        "access",
        "faccessat",
        "faccessat2",
        "getcwd",
        "readlinkat",
        "getdents64",
        "exit",
        "exit_group",
        "futex",
        "getrandom",
        "uname",
        "brk",
        "mmap",
        "munmap",
        "mremap",
        "mprotect",
        "madvise",
        "clock_gettime",
        "gettimeofday",
        "getpid",
        "gettid",
        "getuid",
        "geteuid",
        "getgid",
        "getegid",
        "getppid",
        "sched_getaffinity",
        "fcntl",
        "ioctl",
        "rt_sigaction",
        "rt_sigprocmask",
        "rt_sigreturn",
        "sigaltstack",
    ]
    if os.uname().machine == "x86_64":
        allowed.extend(["stat", "lstat", "readlink"])
    for name in allowed:
        nr = lib.seccomp_syscall_resolve_name(name.encode())
        if nr >= 0 and lib.seccomp_rule_add(ctx, 0x7FFF0000, nr, 0) != 0:
            raise RuntimeError("seccomp_rule_add")

    # Python importlib uses openat. Permit read-only access with no filesystem mutations.
    class Filter(ctypes.Structure):
        _fields_ = [
            ("arg", ctypes.c_uint),
            ("op", ctypes.c_uint),
            ("mask", ctypes.c_uint64),
            ("value", ctypes.c_uint64),
        ]

    flags = Filter(2, 7, os.O_ACCMODE | os.O_CREAT | os.O_TRUNC | os.O_APPEND, 0)
    nr = lib.seccomp_syscall_resolve_name(b"openat")
    if lib.seccomp_rule_add(ctx, 0x7FFF0000, nr, 1, flags) or lib.seccomp_load(ctx):
        raise RuntimeError("seccomp_load")


def main():
    root = Path.cwd()
    restrict()
    for name in root.rglob("*.py"):
        compile(name.read_bytes(), str(name), "exec")
    sys.path.insert(0, str(root))
    suite = unittest.defaultTestLoader.discover("tests", pattern="test_erivo_regression.py")
    result = unittest.TestResult()
    suite.run(result)
    if (
        result.testsRun != 1
        or result.errors
        or result.skipped
        or result.expectedFailures
        or result.unexpectedSuccesses
    ):
        return 2
    # A plain zero exit (e.g. sys.exit(0) during import) cannot count as a test pass.
    return 10 if result.failures else 11


if __name__ == "__main__":
    sys.exit(main())
