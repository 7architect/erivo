#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 2 ]] || fail "Usage: upgrade.sh 1.2.3 /absolute/path/new-backup"
[[ $1 =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Specify an exact version"
[[ -z "${ERIVO_IMAGE:-}" ]] || fail "Unset ERIVO_IMAGE so .env controls the version"
lock_stack
grep -q '^ERIVO_IMAGE=ghcr.io/yaroslavlky/erivo:' .env || fail "Requires an installer-managed .env file"
image="ghcr.io/yaroslavlky/erivo:$1"
docker pull "$image"
trap 'if [[ ${paused:-} == yes ]]; then start_stack; fi' EXIT
archive_stack "$2"
paused=no
sed -i "s|^ERIVO_IMAGE=.*|ERIVO_IMAGE=$image|" .env
start_stack
doctor
