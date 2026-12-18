#!/bin/sh
set -eu
cd "$(dirname "$0")"
export WORK_DIR="${WORK_DIR:-${WORK:-/work}}"
export VERIFIER_LOGS_DIR="${VERIFIER_LOGS_DIR:-/logs/verifier}"
exec make --no-print-directory -s verify
