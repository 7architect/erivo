#!/usr/bin/env bash
set -euo pipefail

image=${1:?Supply the local image tag}
volume=$(docker volume create)
container=""
restored=""
cleanup() {
  if [[ -n "$container" ]]; then docker rm -f "$container" >/dev/null; fi
  if [[ -n "$restored" ]]; then docker volume rm "$restored" >/dev/null; fi
  docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT

start() {
  container=$(docker run -d -p 127.0.0.1::8000 -v "$1:/data" "$image")
  origin="http://$(docker port "$container" 8000/tcp)"
  curl -fsS --retry 30 --retry-all-errors --retry-delay 1 "$origin/health/ready"
}

SMOKE_PASSWORD=$(openssl rand -hex 18)
export SMOKE_PASSWORD
probe="$(dirname "$0")/smoke_recovery.py"
start "$volume"
SMOKE_MARKER=$(date +%s)
export SMOKE_MARKER
docker exec -i -e SMOKE_PASSWORD -e SMOKE_MARKER "$container" python - lite first < "$probe"
key=$(docker exec "$container" sha256sum /data/.secret-key)
docker stop "$container" >/dev/null
docker rm "$container" >/dev/null
container=""

restored=$(docker volume create)
docker run --rm -v "$volume:/data:ro" "$image" tar -C /data -czf - . |
  docker run --rm -i -v "$restored:/data" "$image" tar -C /data -xzf -
started=$SECONDS
start "$restored"
[[ "$key" == "$(docker exec "$container" sha256sum /data/.secret-key)" ]]
docker exec -i -e SMOKE_PASSWORD -e SMOKE_MARKER "$container" python - lite restored < "$probe"
echo "Lite recovery passed in $((SECONDS - started))s from restored volume startup"
echo "Recovered the last pre-backup probe (Unix time $SMOKE_MARKER, 1s resolution)"
