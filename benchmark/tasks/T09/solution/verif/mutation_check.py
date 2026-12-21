#!/usr/bin/env python3
"""Mutation sanity check for the T09 self-checks (not part of run.sh).

Injects single functional bugs into a scratch copy of the RTL and confirms
that the regression in verif/run_tests.py reports failures for each of them.
Usage: python3 verif/mutation_check.py [mutant_name]
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUTANTS = [
    ("fwd_priority", "ex_a_sel   <= {~m1_ex & m1_mem, m1_ex, ~m1_ex & ~m1_mem};",
     "ex_a_sel   <= {m1_mem, m1_ex & ~m1_mem, ~m1_ex & ~m1_mem};"),
    ("no_wb_bypass", "assign d_b = ((wb_rd == ra2) & (ra2 != 5'd0)) ? wb_result : rf2;",
     "assign d_b = rf2;"),
    ("no_load_use", "assign loaduse = id_valid & id_lu;", "assign loaduse = 1'b0;"),
    ("lb_zero_ext", "2'b00:   ld_data = {{24{~mem_insn[14] & ld_sh[7]}}, ld_sh[7:0]};",
     "2'b00:   ld_data = {24'b0, ld_sh[7:0]};"),
    ("sh_lane", "2'b01:   ex_wstrb = alu_sum[1] ? 4'b1100 : 4'b0011;",
     "2'b01:   ex_wstrb = 4'b0011;"),
    ("link_value", "assign mem_pc_inc  = mem_pc + 30'd1;", "assign mem_pc_inc  = mem_pc + 30'd2;"),
    ("jalr_bit1_misalign", "assign ex_tgt_mis = ex_take & ex_tgt[1];", "assign ex_tgt_mis = 1'b0;"),
    ("bge_as_blt", "(ex_branch & ((ex_insn[14] ? cmp_lt : cmp_eq) ^ ex_insn[12]));",
     "(ex_branch & ((ex_insn[14] ? cmp_lt : cmp_eq) ^ (ex_insn[12] & ~ex_insn[14])));"),
    ("sra_as_srl", "assign sh_out = $signed({ex_sra & sh_in[31], sh_in}) >>> alu_b[4:0];",
     "assign sh_out = {1'b0, sh_in} >> alu_b[4:0];"),
    ("mtval_illegal", "(mem_cause == 4'd2) ? mem_insn :", "(mem_cause == 4'd2) ? 32'b0 :"),
    ("mepc_low_bits", "12'h305: mtvec    <= csr_wdata[31:2];", "12'h305: mtvec    <= csr_wdata[31:2] + 30'd1;"),
    ("misa_writable", "d_csr = csr_known & ~(csr_ro & csr_wr);", "d_csr = csr_known;"),
    ("mpie_on_trap", "      mpie   <= mie;\n      mie    <= 1'b0;", "      mie    <= 1'b0;"),
    ("flush_keeps_ex", "    else if (mem_redirect) mem_valid <= 1'b0;", "    else if (1'b0) mem_valid <= 1'b0;"),
    ("store_on_fault_commit", "wb_valid <= mem_valid & ~stall_mem & ~trap;",
     "wb_valid <= mem_valid & ~stall_mem & ~(mem_valid & mem_exc);"),
    ("req_not_held", "assign dmem_req_valid = mem_valid & mem_req & ~rsp_wait;",
     "assign dmem_req_valid = mem_valid & mem_req & ~rsp_wait & dmem_req_ready;"),
    ("sltu_as_slt", "3'b011: alu_out = {31'b0, alu_ltu};", "3'b011: alu_out = {31'b0, alu_lt};"),
    ("x0_forwarded", "assign d_rd = d_wr ? id_insn[11:7] : 5'd0;", "assign d_rd = id_insn[11:7];"),
    ("no_async_reset_ex", "if (!rst_n) ex_valid <= 1'b0;\n    else if (mem_redirect) ex_valid <= 1'b0;",
     "if (mem_redirect) ex_valid <= 1'b0;"),
    ("no_async_reset_wait", "if (!rst_n) rsp_wait <= 1'b0;\n    else if (dmem_req_valid",
     "if (dmem_req_valid"),
]


def main():
    source = (ROOT / "rtl" / "rv32i_five_stage_cpu.sv").read_text()
    undetected = []
    ran = 0
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    for name, old, new in MUTANTS:
        if only and only != name:
            continue
        ran += 1
        if source.count(old) != 1:
            print(f"SKIP {name}: pattern not found exactly once")
            undetected.append(name)
            continue
        with tempfile.TemporaryDirectory(prefix="t09_mut_") as tmp:
            tmp = Path(tmp)
            (tmp / "rv32i_five_stage_cpu.sv").write_text(source.replace(old, new))
            shutil.copy(ROOT / "rtl" / "files.f", tmp / "files.f")
            out = tmp / "r.json"
            subprocess.run([sys.executable, str(ROOT / "verif" / "run_tests.py"), "--quick",
                            "--rtl-dir", str(tmp), "--output", str(out)],
                           capture_output=True, text=True)
            result = json.loads(out.read_text())
            failed = [t["name"] for t in result["tests"] if not t["passed"]]
            if "BUILD/iverilog" in failed:
                print(f"INVALID  {name}: mutant does not compile")
                undetected.append(name)
                continue
            print(f"{'DETECTED' if failed else 'MISSED  '} {name}: {len(failed)} failing tests"
                  + (f" e.g. {failed[0]}" if failed else ""))
            if not failed:
                undetected.append(name)
    print(f"{ran - len(undetected)}/{ran} mutants detected")
    return 1 if undetected else 0


if __name__ == "__main__":
    raise SystemExit(main())
