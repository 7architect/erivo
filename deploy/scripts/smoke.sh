#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
image=${1:?Specify a local Docker image tag}
work=$(mktemp -d)
for name in primary restored; do
    mkdir "$work/$name"
    cp -R deploy compose.yaml "$work/$name/"
done
echo "Testing in $work"
cd "$work/primary"
cat > .env <<ENV
PRODUCTION=true
ERIVO_IMAGE=$image
POSTGRES_PASSWORD=$(openssl rand -hex 24)
SECRET_KEY=$(openssl rand -hex 32)
METRICS_TOKEN=$(openssl rand -hex 32)
PUBLIC_URL=https://errors.example.org
FRONTEND_ORIGINS=["https://errors.example.org"]
ENABLE_DOCS=false
ENV
export COMPOSE_PROJECT_NAME="erivo-test-$(openssl rand -hex 6)"
export APP_PORT=0
trap 'docker compose down -v' EXIT
start_stack
doctor
SMOKE_PASSWORD=$(openssl rand -hex 18)
export SMOKE_PASSWORD
printf '%s\n' "$SMOKE_PASSWORD" | docker compose exec -T api python -m erivo create-admin --email owner@example.test
SMOKE_MARKER=$(date +%s)
export SMOKE_MARKER
docker compose exec -T -e SMOKE_PASSWORD -e SMOKE_MARKER api python - pro first < deploy/scripts/smoke_recovery.py
docker compose exec -T valkey valkey-cli SET backup_probe 42
./deploy/scripts/backup.sh "$work/backup"
docker compose down -v
cd "$work/restored"
export COMPOSE_PROJECT_NAME="$COMPOSE_PROJECT_NAME-restore"
started=$SECONDS
./deploy/scripts/restore.sh "$work/backup"
docker compose exec -T -e SMOKE_PASSWORD -e SMOKE_MARKER api python - pro restored < deploy/scripts/smoke_recovery.py
[[ $(docker compose exec -T valkey valkey-cli GET backup_probe) == 42 ]]
echo "Pro recovery and new event delivery passed in $((SECONDS - started))s from restore start"
echo "Recovered the last pre-backup probe (Unix time $SMOKE_MARKER, 1s resolution)"
