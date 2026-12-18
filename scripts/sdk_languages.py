"""Run the Go and Java error examples against a fresh local Erivo Lite server."""

import argparse
import hashlib
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

from sdk_check import event, local_env, local_server, register, run

JAVA_VERSION = "8.69.0"
JAVA_SHA256 = "6dccd17074bdf6d630186b28ce0dcd79ceb34a64ca3ceeed85b9b68b0dc9e29c"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", nargs="?", choices=("go", "java", "both"), default="both")
    parser.add_argument("--java-jar", type=Path, help=f"path to sentry-{JAVA_VERSION}.jar")
    args = parser.parse_args()

    check_go = args.language in ("go", "both")
    check_java = args.language in ("java", "both")
    if check_go and not which("go"):
        parser.error("Go must be on PATH")
    jar: Path | None = None
    if check_java:
        if not which("java"):
            parser.error("Java (JDK) must be on PATH")
        if not args.java_jar:
            parser.error("--java-jar is required for Java")
        jar = args.java_jar.resolve()
        try:
            with jar.open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
        except OSError as exc:
            parser.error(str(exc))
        if digest != JAVA_SHA256:
            parser.error(f"SHA-256 mismatch: expected the Sentry Java {JAVA_VERSION} JAR")

    with TemporaryDirectory() as tmp, local_server(Path(tmp)) as client:
        env = dict(local_env(), SENTRY_DSN=register(client))
        if check_go:
            go_env = dict(env, GOWORK="off", GOTOOLCHAIN="local", GOPROXY="off")
            event(
                client,
                run("go", "-C", "go", "run", "-mod=readonly", ".", env=go_env),
                "Go example",
                "sentry.go",
            )
        if jar is not None:
            event(
                client,
                run("java", "-cp", jar, "java/Report.java", env=env),
                "Java example",
                "sentry.java",
            )


if __name__ == "__main__":
    main()
