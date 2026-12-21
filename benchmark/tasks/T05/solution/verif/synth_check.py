#!/usr/bin/env python3
"""Synthesizability check: generic Yosys synthesis of asynchronous_fifo.

Usage: synth_check.py <rtl_dir> <WIDTH> <DEPTH> <work_dir>

Runs `synth -flatten` + `abc -g cmos2` style generic mapping, then verifies
  * Yosys finishes without error and `check -assert` is clean,
  * no latches are inferred,
  * the flop count is exactly DEPTH*WIDTH (unreset storage) + 6*(log2(DEPTH)+1)
    + 2 async-reset control flops (2 Gray pointers, 2 two-stage synchronisers,
    registered full and valid flags).
Prints SYNTH_PASS/SYNTH_FAIL with the generic cell statistics.
"""
import json
import os
import subprocess
import sys


def main():
    rtl_dir, width, depth, work = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    os.makedirs(work, exist_ok=True)
    files = []
    with open(os.path.join(rtl_dir, "files.f")) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                files.append(os.path.join(rtl_dir, line))
    stat = os.path.join(work, "stat.json")
    script = "; ".join(
        ["read_verilog -sv " + f for f in files] + [
            "chparam -set WIDTH %d -set DEPTH %d asynchronous_fifo" % (width, depth),
            "synth -top asynchronous_fifo -flatten",
            "abc -g AND,NAND,OR,NOR,XOR,XNOR,MUX,AOI3,OAI3",
            "opt_clean -purge",
            "check -assert",
            "write_verilog -noattr " + os.path.join(work, "netlist_generic.v"),
            "tee -q -o %s stat -json" % stat,
        ])
    res = subprocess.run(["yosys", "-q", "-p", script], text=True, capture_output=True)
    with open(os.path.join(work, "yosys_synth.log"), "w") as fh:
        fh.write(res.stdout + res.stderr)
    if res.returncode != 0:
        print("SYNTH_FAIL yosys returned %d: %s" % (res.returncode, (res.stdout + res.stderr)[-1500:]))
        return 1
    cells = json.load(open(stat))["design"]["num_cells_by_type"]
    pw = (depth - 1).bit_length() + 1
    ffs = {k: v for k, v in cells.items() if "DFF" in k or "FF_" in k}
    latches = {k: v for k, v in cells.items() if "LATCH" in k or k.startswith("$_SR_")}
    rst_ffs = sum(v for k, v in ffs.items() if k.startswith("$_DFF_PN0") or k.startswith("$_DFFE_PN0"))
    mem_ffs = sum(ffs.values()) - rst_ffs
    comb = sum(v for k, v in cells.items() if k not in ffs)
    errs = []
    if latches:
        errs.append("latches inferred: %s" % latches)
    if rst_ffs != 6 * pw + 2:
        errs.append("expected %d async-reset control flops, found %d" % (6 * pw + 2, rst_ffs))
    if mem_ffs != depth * width:
        errs.append("expected %d storage flops, found %d" % (depth * width, mem_ffs))
    summary = "W=%d D=%d cells=%d flops=%d (storage %d, control %d) comb=%d types=%s" % (
        width, depth, sum(cells.values()), sum(ffs.values()), mem_ffs, rst_ffs, comb,
        json.dumps(cells, sort_keys=True).replace('"', ""))
    if errs:
        print("SYNTH_FAIL " + "; ".join(errs) + " | " + summary)
        return 1
    print("SYNTH_PASS " + summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
