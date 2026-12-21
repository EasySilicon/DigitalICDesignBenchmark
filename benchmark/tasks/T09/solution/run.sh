#!/usr/bin/env bash
# T09 self-check entry point.  Usage: ./run.sh   (optional: BENCH_SEED=<int> ./run.sh)
# Builds the testbench with Icarus Verilog, runs the whole regression against the
# Python reference model and writes results.json.  Exit status is zero only when
# every test passed.
set -euo pipefail
cd "$(dirname "$0")"
export BENCH_SEED="${BENCH_SEED:-20260925}"
exec python3 verif/run_tests.py --seed "${BENCH_SEED}" --output results.json
