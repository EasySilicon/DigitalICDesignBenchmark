#!/usr/bin/env bash
# T07 self-test entry point.  Usage:  ./run.sh        (BENCH_SEED defaults to 20260925)
#                                     BENCH_SEED=123 ./run.sh
# Builds the testbench with Icarus Verilog and Verilator (whichever is installed),
# runs every directed and randomized test, writes results.json and returns
# nonzero if anything failed.  Everything is rebuilt from scratch in ./build.
set -u
cd "$(dirname "$0")" || exit 2
if ! command -v python3 >/dev/null 2>&1; then
  echo "run.sh: python3 is required" >&2
  exit 2
fi
exec python3 verif/run_tests.py
