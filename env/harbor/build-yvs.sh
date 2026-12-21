#!/bin/bash
# Compile only the optimized binary. Keep the runtime headers with their driver.
set -euo pipefail
cd /build
dest=$1
if [[ $dest == /opt/netlist ]]; then
    if [[ ! -f /input/netlist.tar ]]; then
        echo 'NETLIST=84b4ec548 requires --build-context netlist-source=DIR containing netlist.tar' >&2
        exit 1
    fi
    echo "7d3376e0ab65f2cac6d0d2bacad5ac4b02322f07b46affc240724564ca0d8810  /input/netlist.tar" | sha256sum -c -
    tar -xf /input/netlist.tar
else
    curl --fail --location --retry 4 --show-error --silent \
        https://codeload.github.com/EasySilicon/YASimulator/tar.gz/36ed5eb2c2e64728e9cb1f37e293b96c509c2917 -o yvs.tgz
    echo "91df31b094fb899c86d83aaaa5f342904495f40d0ea59e4295e04c244453bd36  yvs.tgz" | sha256sum -c -
    tar -xzf yvs.tgz --strip-components=1
fi
# The T10 delayed-open correction is qualified against this exact writer.
echo "8d2827886d59ef9080a908d19b948268476c65c2a8a0ef05f8af5f03375b3b58  include/verilated_saif_c.cpp" | sha256sum -c -
autoconf
./configure
CCACHE_DISABLE=1 make -C src -j "$JOBS" opt
mkdir -p "$dest"
cp -r bin include LICENSE LICENSES "$dest/"
VERILATOR_ROOT="$dest" "$dest/bin/verilator" --version
