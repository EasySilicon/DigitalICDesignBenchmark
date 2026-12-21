#!/usr/bin/env python3
"""Mutation check of the testbench (not part of run.sh; needs iverilog).

Each mutant is a one-line functional bug injected into a private copy of
rtl/apb4_timer.sv.  The testbench must report a failure for every mutant.
Usage: python3 verif/mutation_check.py     (exit 0 = all mutants killed)
"""
import concurrent.futures
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = (ROOT / "rtl" / "apb4_timer.sv").read_text()
TB = ROOT / "verif" / "tb_apb4_timer.sv"
OUT = ROOT / "build" / "mutants"
TESTS = ["reg_access", "count_modes", "irq_w1c", "apb_protocol", "invalid_addr",
         "reset_async", "same_edge", "random_apb", "random_pins", "random_collide",
         "random_reset"]

M = [  # (name, old text, new text)
    ("setup_phase_write", "wire wr      = hit & PWRITE;", "wire wr      = PSEL & addr_ok & PWRITE;"),
    ("status_write_zero_clears", "wr & a_stat & PSTRB[0] & PWDATA[0];", "wr & a_stat & PSTRB[0];"),
    ("status_clear_ignores_strobe", "wr & a_stat & PSTRB[0] & PWDATA[0];", "wr & a_stat & PWDATA[0];"),
    ("status_clear_any_strobe", "wr & a_stat & PSTRB[0] & PWDATA[0];", "wr & a_stat & strb_any & PWDATA[0];"),
    ("load_ignores_strobes", "{4{wr_load}}  & PSTRB;", "{4{wr_load}};"),
    ("count_ignores_strobes", "{4{wr_count}} & PSTRB;", "{4{wr_count}};"),
    ("ctrl_ignores_strobe", "wire       wr_ctrl_b0  = wr & a_ctrl & PSTRB[0];", "wire       wr_ctrl_b0  = wr & a_ctrl;"),
    ("ctrl_wrong_strobe", "wire       wr_ctrl_b0  = wr & a_ctrl & PSTRB[0];", "wire       wr_ctrl_b0  = wr & a_ctrl & PSTRB[1];"),
    ("late_terminal", "wire pend_d = ~clr_pend & (pend_q | term);",
     "reg term_l; always @(posedge clk or negedge rst_n) if (!rst_n) term_l <= 1'b0; else term_l <= term;\n"
     "  wire pend_d = ~clr_pend & (pend_q | term_l);"),
    ("early_terminal", "wire term  = en_q & zero;", "wire term  = en_q & (count_q == 32'd1);"),
    ("pslverr_never", "assign PSLVERR = access & ~addr_ok;", "assign PSLVERR = 1'b0;"),
    ("pslverr_in_setup", "assign PSLVERR = access & ~addr_ok;", "assign PSLVERR = PSEL & ~addr_ok;"),
    ("unaligned_accepted", "& ~(|PADDR[1:0]);", ";"),
    ("high_addr_bits_ignored", "~(|PADDR[11:4]) &", "~(|PADDR[7:4]) &"),
    ("addr_bit11_ignored", "~(|PADDR[11:4]) &", "~(|PADDR[10:4]) &"),
    ("invalid_write_commits", "wire wr      = hit & PWRITE;", "wire wr      = access & ~(|PADDR[1:0]) & PWRITE;"),
    ("invalid_read_returns_data", "wire rd      = hit & ~PWRITE;", "wire rd      = access & ~PWRITE;"),
    ("zero_strobe_blocks_decrement", "wire       wr_cnt_any  = wr_count & strb_any;", "wire       wr_cnt_any  = wr_count;"),
    ("zero_strobe_blocks_autodisable", "wire       wr_ctrl_any = wr & a_ctrl & strb_any;", "wire       wr_ctrl_any = wr & a_ctrl;"),
    ("ctrl_partial_write_no_override", "(~zero | ar_q | wr_ctrl_any)", "(~zero | ar_q)"),
    ("set_beats_clear", "wire pend_d = ~clr_pend & (pend_q | term);", "wire pend_d = (~clr_pend & pend_q) | term;"),
    ("count_write_no_override_dec", "wire dec    = en_q & ~zero & ~wr_cnt_any;", "wire dec    = en_q & ~zero;"),
    ("count_write_no_override_reload", "wire reload = term & ar_q & ~wr_cnt_any;", "wire reload = term & ar_q;"),
    ("reload_without_auto_reload", "wire reload = term & ar_q & ~wr_cnt_any;", "wire reload = term & ~wr_cnt_any;"),
    ("no_auto_disable", "(en_q & (~zero | ar_q | wr_ctrl_any))", "en_q"),
    ("disable_also_in_reload_mode", "(~zero | ar_q | wr_ctrl_any)", "(~zero | wr_ctrl_any)"),
    ("sync_reset", "always @(posedge clk or negedge rst_n) begin", "always @(posedge clk) begin"),
    ("irq_ignores_enable", "assign irq = pend_q & ie_q;", "assign irq = pend_q;"),
    ("irq_registered", "assign irq = pend_q & ie_q;",
     "reg irq_r; always @(posedge clk or negedge rst_n) if (!rst_n) irq_r <= 1'b0; else irq_r <= pend_q & ie_q;\n"
     "  assign irq = irq_r;"),
    ("pready_always", "assign PREADY  = access;", "assign PREADY  = 1'b1;"),
    ("pready_psel_only", "assign PREADY  = access;", "assign PREADY  = PSEL;"),
    ("access_ignores_psel", "wire access  = PSEL & PENABLE;", "wire access  = PENABLE;"),
    ("lookahead_bug", "assign bw[4] = dec   & z_lo;", "assign bw[4] = dec   & nz[3];"),
    ("borrow_bug_bit3", "~(count_q[4*k] | count_q[4*k+1] | count_q[4*k+2]);", "~(count_q[4*k] | count_q[4*k+1]);"),
    ("pprot_checked", "wire wr      = hit & PWRITE;", "wire wr      = hit & PWRITE & ~PPROT[0];"),
    ("ctrl_bit3_implemented_as_ie", "wire ie_d = wr_ctrl_b0 ? PWDATA[2] : ie_q;", "wire ie_d = wr_ctrl_b0 ? (PWDATA[2] | PWDATA[3]) : ie_q;"),
    ("reload_uses_new_load", "({32{reload}} & load_q)", "({32{reload}} & (wr_load ? PWDATA : load_q))"),
    ("read_clears_pending", "wire pend_d = ~clr_pend & (pend_q | term);", "wire pend_d = ~clr_pend & ~(rd & a_stat) & (pend_q | term);"),
    ("load_not_reset", "      load_q  <= 32'd0;\n      count_q", "      count_q"),
    ("count_held_when_one", "wire dec    = en_q & ~zero & ~wr_cnt_any;", "wire dec    = en_q & ~zero & ~wr_cnt_any & (count_q != 32'd1);"),
    ("pending_cleared_by_ctrl_write", "wire pend_d = ~clr_pend & (pend_q | term);", "wire pend_d = ~clr_pend & ~wr_ctrl_any & (pend_q | term);"),
    ("status_clear_in_setup", "wire       clr_pend    = wr & a_stat", "wire       clr_pend    = PSEL & PWRITE & addr_ok & a_stat"),
    ("prdata_reserved_ctrl_bit", "({2{r_ctrl}} & {ie_q, ar_q});", "({2{r_ctrl}} & {ie_q | pend_q, ar_q});"),
    ("status_upper_bits_nonzero", "({2{r_ctrl}} & {ie_q, ar_q});", "({2{r_ctrl}} & {ie_q, ar_q}) | {2{r_stat & pend_q}};"),
    ("enable_counts_same_edge", "wire dec    = en_q & ~zero & ~wr_cnt_any;", "wire dec    = (wr_ctrl_b0 ? PWDATA[0] : en_q) & ~zero & ~wr_cnt_any;"),
]


def run_mutant(item):
    name, old, new = item
    if SRC.count(old) != 1:
        return name, None, f"pattern occurs {SRC.count(old)} times"
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "apb4_timer.sv").write_text(SRC.replace(old, new))
    c = subprocess.run(["iverilog", "-g2012", "-o", str(d / "tb.vvp"),
                        str(d / "apb4_timer.sv"), str(TB)], capture_output=True, text=True)
    if c.returncode:
        return name, None, "compile error: " + c.stderr[-300:]
    for t in TESTS:
        try:
            r = subprocess.run(["vvp", "-N", str(d / "tb.vvp"), f"+TEST={t}", "+SEED=1"],
                               capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return name, True, f"killed by {t} (timeout)"
        if r.returncode != 0 or f"TB_RESULT PASS test={t}" not in r.stdout:
            first = next((l for l in r.stdout.splitlines() if l.startswith("ERROR")), "")
            return name, True, f"killed by {t}: {first[:150]}"
    return name, False, "SURVIVED"


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(run_mutant, M))
    bad = 0
    for name, killed, info in results:
        status = "KILLED " if killed else ("INVALID" if killed is None else "ALIVE  ")
        bad += killed is not True
        print(f"{status} {name:34s} {info}")
    print(f"{len(results) - bad}/{len(results)} mutants killed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
