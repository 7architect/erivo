#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

fail() {
    echo "$*" >&2
    exit 1
}

preflight() {
    command -v docker >/dev/null || fail "Install Docker and Docker Compose v2 first"
    docker info >/dev/null
    docker compose version
    docker compose config --quiet
}

lock_stack() {
    exec 9<.
    flock -n 9 || fail "Another deployment operation is running"
}

start_stack() {
    docker compose up --wait --wait-timeout 180 --no-build api worker beat
}

doctor() {
    preflight
    docker compose ps
    for role in postgres valkey api worker beat; do
        container=$(docker compose ps -q "$role")
        [[ -n "$container" ]] || fail "$role is not running"
        for id in $container; do
            status=$(docker inspect -f '{{.State.Health.Status}}' "$id")
            [[ "$status" == healthy ]] || fail "$role is $status"
        done
    done
    docker compose exec -T api python - <<'PY'
import os
from urllib.request import Request, urlopen

from erivo.core.settings import Settings

settings = Settings()
for path in ["/health/ready", "/api/0/", "/"]:
    with urlopen(f"http://127.0.0.1:8000{path}", timeout=5) as response:
        print(path, response.status)
if settings.METRICS_TOKEN:
    request = Request("http://127.0.0.1:8000/metrics", headers={
        "Authorization": "Bearer " + settings.METRICS_TOKEN
    })
    with urlopen(request, timeout=5) as response:
        for line in response.read().decode().splitlines():
            if line.startswith("erivo_stream_"):
                print(line)
if not settings.PRODUCTION:
    print("Warning: production validation is disabled")
print("Local file volume free bytes", os.statvfs("/data").f_bavail * os.statvfs("/data").f_frsize)
PY
}

require_local() {
    docker compose exec -T api python -c 'from erivo.core.settings import Settings; raise SystemExit(Settings().FILE_STORAGE != "local")' || fail "Only local file storage is supported. Take a synchronized bucket snapshot for S3."
    [[ -f .env ]] || fail "Missing deployment .env"
    [[ -z "$(docker compose --profile single ps -q all)" ]] || fail "Use split API, worker and beat roles"
}

archive_stack() {
    local target=$1
    [[ "$target" == /* ]] || fail "Specify an absolute path for the new backup"
    doctor
    require_local
    mkdir -m 700 -- "$target"
    cp .env "$target/.env"
    paused=yes
    docker compose stop api beat worker valkey
    docker compose exec -T postgres pg_dump -U erivo -Fc erivo > "$target/postgres.dump"
    docker compose exec -T postgres pg_restore --list < "$target/postgres.dump" >/dev/null
    docker compose run --rm --no-deps -T --entrypoint tar migrate -C /data -czf - . > "$target/files.tar.gz"
    docker compose run --rm --no-deps -T --entrypoint tar valkey -C /data -czf - . > "$target/valkey.tar.gz"
    (
        cd "$target"
        tar -tzf files.tar.gz >/dev/null
        tar -tzf valkey.tar.gz >/dev/null
        sha256sum .env postgres.dump files.tar.gz valkey.tar.gz > SHA256SUMS
    )
    echo "Backup complete. Protect $target as a secret."
}
