#!/usr/bin/env bash
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
cd "${WORK_DIR:-/workspace}"
cp -R "$src"/{rtl,verif,run.sh,README.md} .
if [[ -f "$src/LICENSE.upstream" ]]; then cp "$src/LICENSE.upstream" .; fi
exec ./run.sh
