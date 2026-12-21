#!/usr/bin/env bash
# T04 self-test entry point.  Run from the workspace root (or anywhere):
#   ./run.sh                 # BENCH_SEED defaults to 1
#   BENCH_SEED=1234 ./run.sh
# Writes results.json; exits non-zero on any failure.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export BENCH_SEED="${BENCH_SEED:-1}"
exec python3 verif/run_tests.py
