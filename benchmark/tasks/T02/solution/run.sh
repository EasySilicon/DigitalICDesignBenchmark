#!/usr/bin/env bash
# T02 synchronous FIFO - self-checking regression entry point.
# Usage: ./run.sh            (BENCH_SEED defaults to 1)
#        BENCH_SEED=42 ./run.sh
# Writes results.json in the workspace root; exit status 0 only on a real pass.
set -u
cd "$(dirname "$0")" || exit 2
if ! command -v python3 >/dev/null 2>&1; then
  echo "run.sh: python3 is required" >&2
  exit 2
fi
rm -f results.json
python3 verif/run_tests.py
rc=$?
if [ ! -s results.json ]; then
  echo "run.sh: results.json was not produced" >&2
  [ "$rc" -eq 0 ] && rc=3
fi
exit "$rc"
