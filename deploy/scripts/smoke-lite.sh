#!/usr/bin/env bash
set -euo pipefail

image=${1:?Supply the local image tag}
volume=$(docker volume create)
container=""
cleanup() {
  if [[ -n "$container" ]]; then docker rm -f "$container" >/dev/null; fi
  docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT

start() {
  container=$(docker run -d -p 127.0.0.1::8000 -v "$volume:/data" "$image")
  origin="http://$(docker port "$container" 8000/tcp)"
  curl -fsS --retry 30 --retry-all-errors --retry-delay 1 "$origin/health/ready"
}

start
export LITE_PASSWORD=$(openssl rand -hex 18)
for stage in first restored; do
  python3 - "$origin" "$stage" <<'PY'
import json
import os
import sys
from urllib.request import Request, urlopen

origin, stage = sys.argv[1:]
def api(route, body=None, token=None):
    headers = {"Content-Type": "application/json", "Origin": origin}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body else None
    with urlopen(Request(origin + "/api/0/auth/" + route + "/", data, headers),timeout=10) as response:
        return json.loads(response.read() or "null")

credentials = {"email": "owner@example.test", "password": os.environ["LITE_PASSWORD"]}
assert api("options")["setup"] == (stage == "first")
if stage == "first":
    api("bootstrap", credentials)
assert not api("options")["setup"]
assert api("me", token=api("login", credentials)["token"])["is_superuser"]
PY
  if [[ "$stage" == first ]]; then
    key=$(docker exec "$container" sha256sum /data/.secret-key)
    docker stop "$container" >/dev/null
    docker rm "$container" >/dev/null
    container=""
    start
    [[ "$key" == "$(docker exec "$container" sha256sum /data/.secret-key)" ]]
  fi
done
echo "Lite bootstrap and volume recovery passed"
