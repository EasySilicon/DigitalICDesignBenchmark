#!/usr/bin/env bash
# T08 self-check entry point.  Usage: ./run.sh   (optional: BENCH_SEED=<int>, default 20260925)
set -euo pipefail
cd "$(dirname "$0")"
exec python3 verif/run_tests.py
