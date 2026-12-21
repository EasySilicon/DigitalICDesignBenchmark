ARG BASE=openroad/ubuntu24.04-dev:latest
FROM ${BASE}
USER root
COPY rootfs/ /
ARG ORFS_REVISION
RUN test -n "$ORFS_REVISION" && echo "$ORFS_REVISION" >/opt/orfs/REVISION && ln -s ../bin/yosys-abc /opt/oss/lib/yosys-abc
ENV PATH="/opt/oss/bin:${PATH}" VERILATOR_ROOT=/usr/local/share/verilator OBJCACHE="" PYTHONDONTWRITEBYTECODE=1
RUN printf '%s\n' '#!/bin/sh' 'export LD_LIBRARY_PATH=/opt/openroad/opt/or-tools/lib:/opt/openroad/usr/lib/x86_64-linux-gnu' 'exec /opt/openroad/usr/bin/openroad "$@"' >/usr/local/bin/openroad && \
    chmod +x /usr/local/bin/openroad /opt/benchmark_eda/yosys_slang.py && \
    for kit in /opt/benchmark_eda /opt/t08_eda; do ln -s /opt/orfs/flow /opt/dicd/vendor/asap7 "$kit"/; done && \
    ln -s /opt/dicd/vendor/lambdapdk_fakeram7 /opt/t08_eda/ && \
    useradd -m -s /bin/bash candidate
RUN python3 -c 'import yaml' && yosys -m slang -p 'help read_slang' >/dev/null && \
    openroad -version && sta -version && verilator --version && iverilog -V && vvp -V && \
    echo "module array_smoke; int p[0:1] = '{3,5}; initial if (p[1] !== 5) \$fatal; endmodule" > /tmp/array.sv && \
    iverilog -g2012 -o /tmp/array.vvp /tmp/array.sv && vvp /tmp/array.vvp && rm /tmp/array.sv /tmp/array.vvp && \
    VERILATOR_ROOT=/opt/netlist /opt/netlist/bin/verilator --version
WORKDIR /workspace
