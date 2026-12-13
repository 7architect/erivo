#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 1 ]] || fail "Usage: backup.sh /absolute/path/new-backup"
lock_stack
trap 'if [[ ${paused:-} == yes ]]; then start_stack; fi' EXIT
archive_stack "$1"
