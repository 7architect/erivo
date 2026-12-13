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
start_stack
doctor
docker compose exec -T postgres psql -U erivo -d erivo -v ON_ERROR_STOP=1 -c "CREATE TABLE backup_probe(value int); INSERT INTO backup_probe VALUES(42);"
docker compose exec -T api sh -c 'echo 42 > /data/backup_probe'
docker compose exec -T valkey valkey-cli SET backup_probe 42
./deploy/scripts/backup.sh "$work/backup"
docker compose down -v
cd "$work/restored"
export COMPOSE_PROJECT_NAME="$COMPOSE_PROJECT_NAME-restore"
./deploy/scripts/restore.sh "$work/backup"
[[ $(docker compose exec -T postgres psql -U erivo -d erivo -tA -c 'SELECT value FROM backup_probe') == 42 ]]
[[ $(docker compose exec -T api cat /data/backup_probe) == 42 ]]
[[ $(docker compose exec -T valkey valkey-cli GET backup_probe) == 42 ]]
docker compose down -v
echo "Database, file and Valkey recovery validated"
