#!/usr/bin/env bash
# T05 asynchronous FIFO: full self-checking regression.
#   BENCH_SEED  optional integer master seed (default 12345, deterministic)
#   BENCH_JOBS  optional parallelism (default min(16, nproc))
#   BENCH_NTX   optional read transactions per random test (default 100000)
# Builds from scratch under build/run, writes results.json, exits non-zero on
# any failure.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export BENCH_SEED="${BENCH_SEED:-12345}"
exec python3 verif/run_all.py
