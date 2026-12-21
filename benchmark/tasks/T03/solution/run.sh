#!/usr/bin/env bash
# T03 apb4_timer: build and run the complete self-checking regression.
# Usage:  ./run.sh            (BENCH_SEED defaults to 1)
#         BENCH_SEED=42 ./run.sh
# Writes results.json; exits non-zero if any build step or test fails.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
exec python3 verif/run_tests.py "$@"
