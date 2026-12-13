#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 1 && "$1" == /* ]] || fail "Usage: restore.sh /absolute/path/backup"
lock_stack
[[ ! -e .env ]] || fail "Restore to a fresh deployment directory with no .env"
(
    cd "$1"
    sha256sum --strict -c SHA256SUMS
    tar -tzf files.tar.gz >/dev/null
    tar -tzf valkey.tar.gz >/dev/null
)
cp -n "$1/.env" .env
preflight
[[ -z "$(docker compose ps -aq)" ]] || fail "Existing containers found"
project=$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
for volume in postgres valkey files; do
    if docker volume inspect "${project}_$volume" >/dev/null 2>&1; then
        fail "Existing volume ${project}_$volume found"
    fi
done
docker compose pull --policy missing
docker compose up --wait --wait-timeout 90 postgres
docker compose exec -T postgres pg_restore --exit-on-error --single-transaction -U erivo -d erivo < "$1/postgres.dump"
docker compose run --rm --no-deps -T --entrypoint tar migrate -C /data -xzf - < "$1/files.tar.gz"
docker compose run --rm --no-deps -T --entrypoint tar valkey -C /data -xzf - < "$1/valkey.tar.gz"
start_stack
doctor
