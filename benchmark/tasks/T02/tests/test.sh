#!/bin/bash
set -eu
bash /workspace/setup.sh
exec python3 -I -B /tests/trusted/evaluator/harbor_grade.py T02
