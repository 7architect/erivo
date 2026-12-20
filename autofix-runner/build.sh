#!/bin/sh
# Run from this directory. HERMES_SOURCE may point to a local Hermes checkout.
set -eu
umask 022
rev=e032ed516c29b20c40ddf635cfa1fb4743668d65
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
mkdir "$context/hermes"
if [ -z "${HERMES_SOURCE:-}" ]; then
    HERMES_SOURCE="$context/source"
    git init --quiet "$HERMES_SOURCE"
    git -C "$HERMES_SOURCE" fetch --depth 1 https://github.com/NousResearch/hermes-agent.git "$rev"
fi
git -C "$HERMES_SOURCE" archive "$rev" | tar -xf - -C "$context/hermes"
rm -rf "$context/source"
cp Dockerfile ./*.py "$context/"
if [ -n "${BUILD_CA_BUNDLE:-}" ]; then
    cp "$BUILD_CA_BUNDLE" "$context/build-ca.crt"
else
    touch "$context/build-ca.crt"
fi
docker build --target checks -t "${CHECKS_IMAGE:-erivo-checks:python-313}" "$context"
docker build --target agent -t "${AGENT_IMAGE:-erivo-agent:hermes}" "$context"
