#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=${DICD_ROOT:-"$here/../../../.."}
exec "${PYTHON:-python3}" "$root/evaluator/harbor_grade.py" T03 "$@"
