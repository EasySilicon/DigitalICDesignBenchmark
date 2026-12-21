#!/usr/bin/env bash
# T10 self-checking regression.  Usage: [BENCH_SEED=<int>] ./run.sh   (default seed 1)
set -u
cd "$(dirname "$0")"
exec python3 verif/run_all.py
