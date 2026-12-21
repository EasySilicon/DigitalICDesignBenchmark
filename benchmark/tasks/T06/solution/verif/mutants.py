#!/usr/bin/env python3
"""Mutation check of the T06 testbench (optional, not part of run.sh).

Each mutant is a small textual change of rtl/axi4lite_to_apb4_bridge.sv that
models a plausible bridge bug (including the mutant classes named in the task
card).  The mutant is compiled with Icarus Verilog together with the
testbench and every test is run; the testbench is expected to fail at least
one test for every mutant ("killed").  Exit status is non-zero if a mutant
survives.

usage: python3 verif/mutants.py [seed]
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RTL = ROOT / "rtl" / "axi4lite_to_apb4_bridge.sv"
TB = ROOT / "verif" / "tb_bridge.sv"
TESTS = ["directed_basic", "directed_order", "directed_wait", "directed_reset",
         "random_fast", "random_mixed", "random_backpressure", "random_slow_slave",
         "random_aw_lag", "random_w_lag", "random_knobs", "random_reset"]

MUTANTS = [
    ("aw_w_assumed_simultaneous",
     "assign AWREADY = rst_n & ~aw_v_q;", "assign AWREADY = rst_n & ~aw_v_q & (WVALID | w_v_q);"),
    ("aw_w_assumed_simultaneous_capture",
     "aw_v_q <= (aw_v_q | AWVALID) & ~w_fin;\n      w_v_q  <= (w_v_q  | WVALID ) & ~w_fin;",
     "aw_v_q <= (aw_v_q | (AWVALID & WVALID)) & ~w_fin;\n      w_v_q  <= (w_v_q  | (AWVALID & WVALID)) & ~w_fin;"),
    ("commit_in_setup",
     "assign done    = penable_q & PREADY;", "assign done    = psel_q & PREADY;"),
    ("pstrb_always_full",
     "assign PSTRB   = w_strb_q & {4{pwrite_q}};", "assign PSTRB   = {4{pwrite_q}};"),
    ("pstrb_bit_reversed",
     "assign PSTRB   = w_strb_q & {4{pwrite_q}};",
     "assign PSTRB   = {w_strb_q[0], w_strb_q[1], w_strb_q[2], w_strb_q[3]} & {4{pwrite_q}};"),
    ("pstrb_not_zero_on_read",
     "assign PSTRB   = w_strb_q & {4{pwrite_q}};", "assign PSTRB   = w_strb_q;"),
    ("stalled_b_overwritten",
     "assign wr_req  = aw_v_q & w_v_q & ~bvalid_q;", "assign wr_req  = aw_v_q & w_v_q;"),
    ("stalled_r_overwritten",
     "assign rd_req  = ar_v_q & ~rvalid_q;", "assign rd_req  = ar_v_q;"),
    ("pslverr_dropped_write",
     "if (w_fin) bresp_q <= psel_q ? {PSLVERR, 1'b0} : {aw_bad_q, aw_bad_q};",
     "if (w_fin) bresp_q <= psel_q ? 2'b00 : {aw_bad_q, aw_bad_q};"),
    ("pslverr_dropped_read",
     "if (r_fin) rresp_q <= psel_q ? {PSLVERR, 1'b0} : 2'b11;",
     "if (r_fin) rresp_q <= psel_q ? 2'b00 : 2'b11;"),
    ("pslverr_sampled_unqualified",
     "if (r_fin) rresp_q <= psel_q ? {PSLVERR, 1'b0} : 2'b11;",
     "if (r_fin) rresp_q <= psel_q ? {PSLVERR, 1'b0} : 2'b11;\n      else if (penable_q & PSLVERR) rresp_q <= 2'b10;"),
    ("error_read_data_not_zero",
     "(psel_q & ~PSLVERR) ? PRDATA : 32'h0;", "psel_q ? PRDATA : 32'h0;"),
    ("decerr_read_data_not_zero",
     "(psel_q & ~PSLVERR) ? PRDATA : 32'h0;", "(~PSLVERR) ? PRDATA : 32'h0;"),
    ("zero_strobe_reaches_apb",
     "assign w_noapb = aw_bad_q | ~(|w_strb_q);", "assign w_noapb = aw_bad_q;"),
    ("alignment_not_checked",
     "if (aw_hs) aw_bad_q <= (|AWADDR[31:16]) | (|AWADDR[1:0]);",
     "if (aw_hs) aw_bad_q <= (|AWADDR[31:16]);"),
    ("alignment_bit0_only",
     "if (ar_hs) ar_bad_q <= (|ARADDR[31:16]) | (|ARADDR[1:0]);",
     "if (ar_hs) ar_bad_q <= (|ARADDR[31:16]) | ARADDR[0];"),
    ("range_bit16_ignored",
     "if (aw_hs) aw_bad_q <= (|AWADDR[31:16]) | (|AWADDR[1:0]);",
     "if (aw_hs) aw_bad_q <= (|AWADDR[31:17]) | (|AWADDR[1:0]);"),
    ("range_bit31_ignored",
     "if (ar_hs) ar_bad_q <= (|ARADDR[31:16]) | (|ARADDR[1:0]);",
     "if (ar_hs) ar_bad_q <= (|ARADDR[30:16]) | (|ARADDR[1:0]);"),
    ("decerr_as_slverr",
     "{aw_bad_q, aw_bad_q}", "{aw_bad_q, 1'b0}"),
    ("fixed_write_priority",
     "if (gnt_w | gnt_r) pref_rd_q <= gnt_w;", "if (gnt_w | gnt_r) pref_rd_q <= 1'b0;"),
    ("fixed_read_priority",
     "if (gnt_w | gnt_r) pref_rd_q <= gnt_w;", "if (gnt_w | gnt_r) pref_rd_q <= 1'b1;"),
    ("read_preferred_after_reset",
     "pref_rd_q <= 1'b0;\n      bvalid_q", "pref_rd_q <= 1'b1;\n      bvalid_q"),
    ("pwdata_changes_during_read",
     "assign PWDATA  = w_data_q & {32{pwrite_q}};", "assign PWDATA  = w_data_q;"),
    ("pprot_always_from_aw",
     "assign PPROT   = pwrite_q ? aw_prot_q : ar_prot_q;", "assign PPROT   = aw_prot_q;"),
    ("paddr_always_from_ar",
     "{pwrite_q ? aw_addr_q : ar_addr_q, 2'b00}", "{ar_addr_q, 2'b00}"),
    ("penable_drops_on_wait",
     "penable_q <= psel_q & ~done;", "penable_q <= psel_q & ~penable_q;"),
    ("no_setup_cycle",
     "penable_q <= psel_q & ~done;", "penable_q <= idle ? (start_w | start_r) : ~done;"),
    ("psel_not_released",
     "psel_q    <= idle ? (start_w | start_r) : ~done;",
     "psel_q    <= idle ? (start_w | start_r) : 1'b1;"),
    ("ready_high_in_reset",
     "assign AWREADY = rst_n & ~aw_v_q;", "assign AWREADY = ~aw_v_q;"),
    ("synchronous_reset",
     "always_ff @(posedge clk or negedge rst_n) begin", "always_ff @(posedge clk) begin"),
    ("aw_buffer_survives_reset",
     "    if (!rst_n) begin\n      aw_v_q    <= 1'b0;", "    if (!rst_n) begin\n      aw_v_q    <= aw_v_q;"),
    ("bvalid_survives_reset",
     "      bvalid_q  <= 1'b0;\n      rvalid_q  <= 1'b0;", "      bvalid_q  <= bvalid_q;\n      rvalid_q  <= 1'b0;"),
    ("psel_survives_reset",
     "      psel_q    <= 1'b0;\n      penable_q <= 1'b0;", "      psel_q    <= psel_q;\n      penable_q <= penable_q;"),
    ("pref_survives_reset",
     "pref_rd_q <= 1'b0;\n      bvalid_q", "pref_rd_q <= pref_rd_q;\n      bvalid_q"),
    ("ar_buffer_survives_reset",
     "      ar_v_q    <= 1'b0;\n      aw_bad_q", "      ar_v_q    <= ar_v_q;\n      aw_bad_q"),
    ("w_buffer_survives_reset",
     "      w_v_q     <= 1'b0;\n", "      w_v_q     <= w_v_q;\n"),
    ("bvalid_drops_without_bready",
     "bvalid_q <= w_fin | (bvalid_q & ~BREADY);", "bvalid_q <= w_fin;"),
    ("rvalid_ignores_rready",
     "rvalid_q <= r_fin | (rvalid_q & ~RREADY);", "rvalid_q <= r_fin | rvalid_q;"),
    ("aw_overwritten_when_full",
     "assign aw_hs = AWVALID & ~aw_v_q;", "assign aw_hs = AWVALID;"),
    ("w_data_overwritten_when_full",
     "assign w_hs  = WVALID  & ~w_v_q;", "assign w_hs  = WVALID;"),
    ("write_waits_for_idle_read_side",
     "assign gnt_w   = idle & wr_req & ~(rd_req &  pref_rd_q);",
     "assign gnt_w   = idle & wr_req & ~pref_rd_q;"),
    ("wdata_upper_half_lost",
     "if (w_hs)  w_data_q <= WDATA;", "if (w_hs)  w_data_q <= {16'h0, WDATA[15:0]};"),
    ("paddr_bit15_lost",
     "aw_addr_q <= AWADDR[15:2];", "aw_addr_q <= {1'b0, AWADDR[14:2]};"),
]


def run_mutant(name, old, new, seed, work):
    text = RTL.read_text()
    if text.count(old) != 1:
        return name, "BAD_PATTERN", ""
    mut = work / f"{name}.sv"
    mut.write_text(text.replace(old, new))
    vvp = work / f"{name}.vvp"
    comp = subprocess.run(["iverilog", "-g2012", "-o", str(vvp), str(mut), str(TB)],
                          capture_output=True, text=True)
    if comp.returncode:
        return name, "COMPILE_ERROR", comp.stderr[-300:]
    killers, first = [], ""
    for test in TESTS:
        try:
            out = subprocess.run(["vvp", "-N", str(vvp), f"+TEST={test}", f"+SEED={seed}"],
                                 capture_output=True, text=True, timeout=300).stdout
        except subprocess.TimeoutExpired:
            out = "TB_ERROR x : timeout"
        if f"TEST_PASS {test}" not in out:
            why = [l for l in out.splitlines() if "TB_ERROR" in l]
            killers.append(test)
            if not first:
                first = f"{test}: " + (why[0].split(" : ", 1)[-1] if why else "no pass marker")
    if killers:
        return name, "KILLED", f"by {len(killers)}/{len(TESTS)} tests; first {first}"
    return name, "SURVIVED", ""


def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    survived = 0
    with tempfile.TemporaryDirectory(prefix="t06_mut_") as tmp:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda m: run_mutant(*m, seed, Path(tmp)), MUTANTS))
    for name, status, detail in results:
        print(f"{status:14s} {name:36s} {detail}")
        if status != "KILLED":
            survived += 1
    print(f"mutants={len(results)} killed={len(results) - survived} not_killed={survived}")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
