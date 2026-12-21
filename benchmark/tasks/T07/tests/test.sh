#!/bin/bash
set -eu
bash /workspace/setup.sh
exec python3 -I -B /tests/trusted/grade.py T07
