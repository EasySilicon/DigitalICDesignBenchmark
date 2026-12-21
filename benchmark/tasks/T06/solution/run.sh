#!/usr/bin/env bash
# T06 AXI4-Lite to APB4 bridge: build + self-checking regression.
#   ./run.sh                 # default seed 20260925
#   BENCH_SEED=1234 ./run.sh # every test seed is derived from BENCH_SEED
# Writes results.json; exits non-zero if anything failed.
set -u
cd "$(dirname "$0")" || exit 2
exec python3 verif/run_tests.py
