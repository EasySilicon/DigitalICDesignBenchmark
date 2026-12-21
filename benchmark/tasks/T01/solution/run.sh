#!/usr/bin/env bash
# Non-interactive regression entry point. Usage: [BENCH_SEED=<int>] ./run.sh
set -u
cd "$(dirname "$0")"
exec python3 verif/run_tests.py
