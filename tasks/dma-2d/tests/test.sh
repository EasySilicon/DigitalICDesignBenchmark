#!/bin/sh
set -eu
cd "$(dirname "$0")"
logs=${VERIFIER_LOGS_DIR:-/logs/verifier}
export WORK_DIR="${WORK_DIR:-${WORK:-/work}}"
mkdir -p "$logs"
external=${REWARD:-}
unset MAKEFLAGS MFLAGS GNUMAKEFLAGS MAKEFILES REWARD
if ! make --no-print-directory -s -j1 all LOGS_DIR="$logs"; then
    echo 0.0 > "$logs/reward.txt"
    echo '{"reward":0.0}' > "$logs/reward.json"
    echo '{"reward":0.0,"reason":"verifier infrastructure failed"}' > "$logs/grade_report.json"
    exit 1
fi
if [ -n "$external" ] && [ "$external" != "$logs/reward.txt" ]; then
    cp "$logs/reward.txt" "$external"
fi
cat "$logs/reward.txt"
