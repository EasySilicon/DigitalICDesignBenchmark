#!/bin/sh
set -eu
cd "$(dirname "$0")"
work=${WORK_DIR:-${WORK:-/work}}
mkdir -p "$work/rtl"
cp rtl/* "$work/rtl/"
