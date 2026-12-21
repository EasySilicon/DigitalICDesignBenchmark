#!/usr/bin/env python3
"""Mutation check for the T07 testbench (optional, not part of run.sh).

Each mutant is a one-line functional change of rtl/direct_mapped_writeback_cache.sv
written to a temporary directory.  The testbench must report at least one failing
test for every mutant ("killed").  Exit status is nonzero if a mutant survives.

Usage: python3 verif/mutants.py [seed]
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RTL = os.path.join(ROOT, "rtl", "direct_mapped_writeback_cache.sv")
TB = os.path.join(ROOT, "verif", "tb_cache.sv")
TESTS = ["ac38_hits", "ac39_clean_miss", "ac40_dirty_evict", "ac41_strobes",
         "ac42_backpressure", "ac43_reset_latency", "random_mixed"]

# name, original text, replacement
MUTANTS = [
    ("omit_dirty_writeback",
     "st <= dirty_rd ? S_WBQ : S_RFQ;", "st <= S_RFQ;"),
    ("writeback_uses_new_tag",
     "wire tag_swap = (st_miss & dirty_rd) | wb_done;",
     "wire tag_swap = 1'b0;"),
    ("refill_uses_victim_tag",
     "wire tag_swap = (st_miss & dirty_rd) | wb_done;",
     "wire tag_swap = (st_miss & dirty_rd);"),
    ("tag_compare_drops_msb",
     "(tag_rd == req_addr[31:8])", "(tag_rd[22:0] == req_addr[30:8])"),
    ("tag_compare_drops_lsb",
     "(tag_rd == req_addr[31:8])", "(tag_rd[23:1] == req_addr[31:9])"),
    ("bad_index_bits",
     "idx_q   <= req_addr[7:4];", "idx_q   <= {1'b0, req_addr[6:4]};"),
    ("bad_word_offset",
     "off_q   <= req_addr[3:2];", "off_q   <= ~req_addr[3:2];"),
    ("missing_write_allocation",
     "wire [127:0]  wline   = st[1] ? mem_rsp_rdata : {4{wdata_q}};   // st[1]=0 only matters in S_RESP",
     "wire [127:0]  wline   = (st[1] & ~wr_q) ? mem_rsp_rdata : {4{wdata_q}};"),
    ("reversed_strobes",
     "wstrb_q <= req_wstrb & {4{req_write}};",
     "wstrb_q <= {req_wstrb[0], req_wstrb[1], req_wstrb[2], req_wstrb[3]} & {4{req_write}};"),
    ("strobes_not_masked_on_read",
     "wstrb_q <= req_wstrb & {4{req_write}};", "wstrb_q <= req_wstrb;"),
    ("duplicate_request_accept",
     "assign req_ready     = st_idle & rst_n;", "assign req_ready     = (st_idle | st_resp) & rst_n;"),
    ("hit_ignores_valid",
     "wire hit_in   = valid_rd & (tag_rd == req_addr[31:8]);",
     "wire hit_in   = (tag_rd == req_addr[31:8]);"),
    ("lookup_uses_stale_index",
     "wire [3:0]   idx_rd   = st[1] ? idx_q : req_addr[7:4];",
     "wire [3:0]   idx_rd   = idx_q;"),
    ("tag_not_stored",
     "wire          tag_upd = st_miss;", "wire          tag_upd = st_miss & dirty_rd;"),
    ("dirty_on_zero_strobe",
     "wire set_dirty = st_resp & (|wstrb_q);", "wire set_dirty = st_resp & wr_q;"),
    ("dirty_never_set",
     "wire set_dirty = st_resp & (|wstrb_q);", "wire set_dirty = 1'b0;"),
    ("dirty_not_cleared_on_refill",
     "dirty_q[idx_q] <= 1'b0;", "dirty_q[idx_q] <= dirty_q[idx_q];"),
    ("valid_not_reset",
     "valid_q <= 16'h0000;", "valid_q <= valid_q;"),
    ("dirty_not_reset",
     "            dirty_q <= 16'h0000;\n        end else begin",
     "            dirty_q <= dirty_q;\n        end else begin"),
    ("nonzero_write_response",
     "wr_q ? 32'h0000_0000 : line_rd", "wr_q ? wdata_q : line_rd"),
    ("refill_before_writeback",
     "S_WBR:   if (mem_rsp_valid) st <= S_RFQ;", "S_WBR:   if (mem_rsp_valid) st <= S_RESP;"),
    ("ignore_mem_req_ready",
     "S_RFQ:   if (mem_req_ready) st <= S_RFR;", "S_RFQ:   st <= S_RFR;"),
    ("ignore_rsp_ready",
     "S_RESP:  if (rsp_ready)     st <= S_IDLE;", "S_RESP:  st <= S_IDLE;"),
    ("ignore_mem_rsp_valid",
     "S_RFR:   if (mem_rsp_valid) st <= S_RESP;", "S_RFR:   st <= S_RESP;"),
    ("ready_not_gated_by_reset",
     "assign req_ready     = st_idle & rst_n;", "assign req_ready     = st_idle;"),
    ("byte_lane_swap",
     "data_mem[gl*128 + gb*8 +: 8] <= wline[gb*8 +: 8];",
     "data_mem[gl*128 + gb*8 +: 8] <= wline[(gb ^ 1)*8 +: 8];"),
]


def main() -> int:
    seed = sys.argv[1] if len(sys.argv) > 1 else "20260925"
    src = open(RTL).read()
    survivors = []
    with tempfile.TemporaryDirectory(prefix="t07_mut_") as tmp:
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print(f"MUTANT {name}: pattern not found exactly once -> script out of date")
                survivors.append(name)
                continue
            mut = os.path.join(tmp, f"{name}.sv")
            open(mut, "w").write(src.replace(old, new))
            vvp = os.path.join(tmp, f"{name}.vvp")
            comp = subprocess.run(["iverilog", "-g2012", "-o", vvp, mut, TB],
                                  capture_output=True, text=True)
            if comp.returncode:
                print(f"MUTANT {name}: does not compile\n{comp.stderr}")
                survivors.append(name)
                continue
            killed_by = None
            for test in TESTS:
                try:
                    run = subprocess.run(["vvp", "-n", vvp, f"+TEST={test}", f"+SEED={seed}"],
                                         capture_output=True, text=True, timeout=120)
                    ok = run.returncode == 0 and f"TEST_PASS {test} " in run.stdout
                except subprocess.TimeoutExpired:
                    ok = False
                if not ok:
                    killed_by = test
                    break
            if killed_by:
                print(f"MUTANT {name}: killed by {killed_by}", flush=True)
            else:
                print(f"MUTANT {name}: SURVIVED", flush=True)
                survivors.append(name)
    print(f"{len(MUTANTS) - len(survivors)}/{len(MUTANTS)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
