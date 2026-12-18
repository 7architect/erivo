#!/usr/bin/env bash
set -euo pipefail

image=${1:?Usage: smoke.sh LOCAL_ERIVO_IMAGE [LOCAL_TRAEFIK_BINARY]}
traefik_binary=${2:-}
root=$(cd -- "$(dirname -- "$0")" && pwd)
work=$(mktemp -d)
project="erivo-ha-smoke-$(openssl rand -hex 6)"
export SMOKE_DB_PASSWORD
SMOKE_DB_PASSWORD=$(openssl rand -hex 24)
umask 077
mkdir "$work"/{routes,tls,trust}

cat > "$work/node.env" <<ENV
ERIVO_IMAGE=$image
ERIVO_ENV_FILE=$work/app.env
ERIVO_FILES_DIR=$work
ERIVO_TRUST_DIR=$work/trust
API_BIND_IP=127.0.0.1
API_PORT=8000
TRAEFIK_IMAGE=traefik:v3.7
EDGE_BIND_IP=127.0.0.1
EDGE_PORT=443
EDGE_CONFIG_DIR=$work/routes
EDGE_CERTS_DIR=$work/tls
ENV
cat > "$work/app.env" <<ENV
PRODUCTION=true
PUBLIC_URL=https://errors.example.org
FRONTEND_ORIGINS=["https://errors.example.org"]
SECRET_KEY=$(openssl rand -hex 32)
DATABASE_URL=postgresql+asyncpg://erivo:$SMOKE_DB_PASSWORD@postgres:5432/erivo
VALKEY_URL=redis://valkey:6379/0
ENABLE_USER_REGISTRATION=true
ENV

# Do not inherit host deployment settings into this disposable stack.
unset ERIVO_IMAGE ERIVO_ENV_FILE ERIVO_FILES_DIR ERIVO_TRUST_DIR API_BIND_IP API_PORT
unset TRAEFIK_IMAGE EDGE_BIND_IP EDGE_PORT EDGE_CONFIG_DIR EDGE_CERTS_DIR
compose=(docker compose --project-name "$project" --env-file "$work/node.env"
  -f "$root/compose.yaml" -f "$root/edge.compose.yaml" -f "$root/smoke.compose.yaml")
if [[ -n "$traefik_binary" ]]; then
  export SMOKE_TRAEFIK_BINARY
  [[ -f "$traefik_binary" && -x "$traefik_binary" ]]
  SMOKE_TRAEFIK_BINARY=$work/traefik
  install -m 755 "$traefik_binary" "$SMOKE_TRAEFIK_BINARY"
  cat > "$work/binary.yaml" <<'YAML'
services:
  edge:
    image: python:3.13-slim
    entrypoint: [/traefik]
    volumes:
      - ${SMOKE_TRAEFIK_BINARY:?Mount a local Linux Traefik binary}:/traefik:ro
YAML
  compose+=(-f "$work/binary.yaml")
fi

replicas=()
cleanup() {
  local result=$?
  trap - EXIT
  set +e
  for id in "${replicas[@]}"; do docker unpause "$id" >/dev/null 2>&1; done
  if (( result != 0 )); then "${compose[@]}" --profile beat --profile ops logs --tail 12 >&2; fi
  if "${compose[@]}" --profile beat --profile ops down --timeout 10 --volumes >/dev/null; then
    rm -rf -- "$work" || result=1
  else
    echo "Не удалось остановить временный проект $project; файлы оставлены в $work" >&2
    result=1
  fi
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"${compose[@]}" --profile ops --profile beat config --quiet
"${compose[@]}" up -d --pull never --wait --wait-timeout 60 postgres valkey
"${compose[@]}" run --rm --no-deps --pull never migrate
"${compose[@]}" up -d --pull never --wait --wait-timeout 100 --scale api=2 --scale worker=2 api worker beat
mapfile -t replicas < <("${compose[@]}" ps -q api)
[[ ${#replicas[@]} -eq 2 ]]
a=$(docker inspect -f '{{.Name}}' "${replicas[0]}")
b=$(docker inspect -f '{{.Name}}' "${replicas[1]}")
sed -e "s/10\.42\.0\.11:8000/${a#/}:8000/" -e "s/10\.42\.0\.12:8000/${b#/}:8000/" \
  "$root/routes.example.yaml" > "$work/routes/erivo.yaml"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=errors.example.org' \
  -addext 'subjectAltName=DNS:errors.example.org' -keyout "$work/tls/privkey.pem" \
  -out "$work/tls/fullchain.pem" 2>/dev/null
"${compose[@]}" up -d --pull never edge
port=$("${compose[@]}" port edge 8443)
port=${port##*:}
# Preserve SNI/Host while forcing all HTTP traffic to the loopback test listener.
request() {
  curl -sS --noproxy '*' --cacert "$work/tls/fullchain.pem" --max-time 4 \
    --connect-to "errors.example.org:443:127.0.0.1:$port" "$@"
}
url=https://errors.example.org
healthy() { request -f "$url/health/ready" >/dev/null 2>&1; }
all_down() { [[ $(request -o /dev/null -w '%{http_code}' "$url/health/ready" 2>/dev/null) == 503 ]]; }
wait_for() {
  local deadline=$((SECONDS + 30))
  until "$@"; do
    if (( SECONDS >= deadline )); then echo "Timed out: $*" >&2; return 1; fi
    sleep 1
  done
}
wait_for healthy
[[ $(request -o /dev/null -w '%{http_code}' "$url/metrics") == 404 ]]

# Registration, ingest and attachment read-back travel through the real TLS proxy.
python_bin=${PYTHON_BIN:-$root/../../.venv/bin/python}
json() { "$python_bin" -c "import json, sys; data = json.load(sys.stdin); print(data$1)"; }
post() { request -f -H 'Content-Type: application/json' "$@"; }
credentials='{"email":"smoke@example.org","password":"disposable-smoke-user-password"}'
post "$url/api/0/auth/register/" -d "$credentials" >/dev/null
token=$(post "$url/api/0/auth/login/" -d "$credentials" | json '["token"]')
auth=(-H "Authorization: Bearer $token")
post "$url/api/0/organizations/" "${auth[@]}" -d '{"name":"Smoke","slug":"smoke"}' >/dev/null
project_url="$url/api/0/projects/smoke/app"
dsn=$(post "$url/api/0/organizations/smoke/projects/" "${auth[@]}" \
  -d '{"name":"App","slug":"app"}' | json '["keys"][0]["dsn"]["public"]')
id=$(openssl rand -hex 16)
attachment='test attachment across replicas'

# Freeze the first replica: TCP can still connect, but readiness times out.
docker pause "${replicas[0]}" >/dev/null
sleep 6 # One full probe interval plus timeout; subsequent requests must not hit the frozen API.
for _ in {1..8}; do healthy; done
{
  printf '{"event_id":"%s","dsn":"%s"}\n' "$id" "$dsn"
  printf '{"type":"event"}\n{"event_id":"%s","message":"HA smoke","level":"error"}\n' "$id"
  printf '{"type":"attachment","filename":"smoke.txt","length":%s}\n%s\n' "${#attachment}" "$attachment"
} | request -f -H 'Content-Type: application/x-sentry-envelope' --data-binary @- \
  "$url/api/${dsn##*/}/envelope/" >/dev/null
attachments_url="$project_url/events/$id/attachments/"
attachment_list() { request -f "${auth[@]}" "$attachments_url" 2>/dev/null | json '[0]["id"]' 2>/dev/null; }
attachment_written() { attachment_id=$(attachment_list); }
wait_for attachment_written

# With both replicas frozen, the edge itself must return 503, not route to either one.
docker pause "${replicas[1]}" >/dev/null
wait_for all_down
docker unpause "${replicas[0]}" >/dev/null
wait_for healthy
[[ $(request -f "${auth[@]}" "$attachments_url$attachment_id/") == "$attachment" ]]
docker unpause "${replicas[1]}" >/dev/null
echo 'HA smoke OK: migration, workers/beat, TLS, readiness failover, 503, shared attachment'
