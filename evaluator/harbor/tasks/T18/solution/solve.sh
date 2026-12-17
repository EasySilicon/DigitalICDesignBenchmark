#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p "${WORK:-/work}/rtl"
cp -R rtl/. "${WORK:-/work}/rtl/"
