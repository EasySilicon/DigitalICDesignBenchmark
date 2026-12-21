#!/usr/bin/env bash
# Optional formal check (SymbiYosys + yices); not part of run.sh.
#   verif/formal/run_formal.sh            # prove (k-induction), bmc, cover
# A copy of the RTL gets eight observation outputs for its request buffers
# (no logic change) so that the induction can relate them to the harness'
# shadow copies.  Work files go to build/formal/.
set -eu
cd "$(dirname "$0")"
out=../../build/formal
mkdir -p "$out"
python3 - "$out/axi4lite_to_apb4_bridge_fv.sv" <<'PY'
import sys
from pathlib import Path
import os
src = Path(os.environ.get("T06_FORMAL_RTL", "../../rtl/axi4lite_to_apb4_bridge.sv")).read_text()
old_port = "  input  logic        PSLVERR\n);"
assert src.count(old_port) == 1 and src.count("\nendmodule") == 1
src = src.replace(old_port, """  input  logic        PSLVERR,
  output logic [13:0] fv_aw_addr, fv_ar_addr,
  output logic [2:0]  fv_aw_prot, fv_ar_prot,
  output logic        fv_aw_bad, fv_ar_bad,
  output logic [31:0] fv_w_data,
  output logic [3:0]  fv_w_strb
);""")
src = src.replace("\nendmodule", """
  assign fv_aw_addr = aw_addr_q;  assign fv_ar_addr = ar_addr_q;
  assign fv_aw_prot = aw_prot_q;  assign fv_ar_prot = ar_prot_q;
  assign fv_aw_bad  = aw_bad_q;   assign fv_ar_bad  = ar_bad_q;
  assign fv_w_data  = w_data_q;   assign fv_w_strb  = w_strb_q;
endmodule""")
Path(sys.argv[1]).write_text(src)
PY
rc=0
sby -f --prefix "$out/run" bridge.sby "$@" > "$out/sby.log" 2>&1 || rc=$?
grep -E "DONE|summary: (engine|successful)|Assert failed|Unreached" "$out/sby.log" || true
exit $rc
