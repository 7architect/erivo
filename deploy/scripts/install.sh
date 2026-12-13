#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 2 ]] || fail "Usage: install.sh https://errors.example.org admin@example.org"
[[ $1 =~ ^https://[a-zA-Z0-9.-]+(:[0-9]{1,5})?$ ]] || fail "Use an HTTPS origin without a trailing slash"
[[ $2 == *@* ]] || fail "Enter the administrator email address"
lock_stack
[[ ! -e .env ]] || fail "Refusing to overwrite .env"
preflight
image=${ERIVO_IMAGE:-$(cat deploy/image 2>/dev/null || true)}
[[ -n "$image" && "$image" != *$'\n'* ]] || fail "Use a deployment release or set ERIVO_IMAGE to a pinned version"
secret_key=$(openssl rand -hex 32)
password=$(openssl rand -hex 24)
metrics_token=$(openssl rand -hex 32)
(
    set -o noclobber
    cat > .env <<ENV
PRODUCTION=true
ERIVO_IMAGE=$image
POSTGRES_PASSWORD=$password
SECRET_KEY=$secret_key
METRICS_TOKEN=$metrics_token
PUBLIC_URL=$1
FRONTEND_ORIGINS=["$1"]
ENABLE_DOCS=false
ENABLE_USER_REGISTRATION=false
ALLOW_PRIVATE_WEBHOOKS=false
ENV
)
docker compose pull --policy missing
start_stack
doctor
docker compose exec api python -m erivo create-admin --email "$2"
echo "Configure your reverse proxy to point $1 to 127.0.0.1:8000"
