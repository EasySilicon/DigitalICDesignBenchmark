#!/bin/bash
set -eu
cd "$(dirname "$0")"
task=benchmark/tasks/T04
mkdir -p "$task" rtl verif evaluator/public
cp -r public "$task/"
# The bundled solution looks for the public bench under its original name.
cp public/tb.sv evaluator/public/tb_T04.sv
if [ -d starter ]; then
    cp -r starter starter.sha256 "$task/"
    cp -r starter/rtl starter/LICENSE.upstream .
fi
if [ -f ppa-policy-v16.json ]; then cp ppa-policy-v16.json "$task/"; fi
