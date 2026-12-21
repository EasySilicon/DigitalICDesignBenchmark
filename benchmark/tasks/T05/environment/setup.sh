#!/bin/bash
set -eu
cd "$(dirname "$0")"
task=benchmark/tasks/T05
mkdir -p "$task" rtl verif
cp -r public "$task/"
if [ -d starter ]; then
    cp -r starter starter.sha256 "$task/"
    cp -r starter/rtl starter/LICENSE.upstream .
fi
if [ -f ppa-policy-v16.json ]; then cp ppa-policy-v16.json "$task/"; fi
