#!/usr/bin/env python3
"""Regression driver for the T06 bridge.  Invoked by ../run.sh.

Builds the self-checking testbench (verif/tb_bridge.sv) against the RTL listed
in rtl/files.f, runs the directed and randomized tests and writes
results.json.  Exit status is zero only if every executed step passed.

Environment:
  BENCH_SEED   optional integer base seed (default 20260925).  All test seeds
               are derived from it deterministically.
  T06_FORMAL   optional; "1" additionally runs verif/formal/run_formal.sh
               (SymbiYosys + yices).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RTL_DIR = ROOT / "rtl"
TB = ROOT / "verif" / "tb_bridge.sv"
BUILD = ROOT / "build"
DEFAULT_SEED = 20260925

DIRECTED = ["directed_basic", "directed_order", "directed_wait", "directed_reset"]
RANDOM = ["random_fast", "random_mixed", "random_backpressure", "random_slow_slave",
          "random_aw_lag", "random_w_lag", "random_knobs", "random_reset"]
N_RANDOM_SEEDS = 6      # Verilator seeds per randomized test
VERILATOR_SCALE = 8     # batch multiplier of the randomized tests (Verilator)
ICARUS_SCALE = 1


def rtl_sources():
    files = []
    for raw in (RTL_DIR / "files.f").read_text().splitlines():
        entry = raw.strip()
        if entry and not entry.startswith("#"):
            files.append(str(RTL_DIR / entry))
    return files


def sh(cmd, timeout, env=None):
    """Run a command; return (returncode, combined output)."""
    try:
        p = subprocess.run(cmd, cwd=ROOT, env=env, text=True, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.returncode, p.stdout
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode(errors="replace")
        return 124, out + "\nTIMEOUT"
    except OSError as exc:
        return 127, str(exc)


def version(cmd):
    rc, out = sh(cmd, 30)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return lines[0] if rc == 0 and lines else None


def derive_seed(base, index):
    """Deterministic 31-bit positive seed derived from the base seed."""
    x = (base * 0x9E3779B1 + index * 0x85EBCA77 + 0x165667B1) & 0xFFFFFFFF
    x ^= x >> 15
    x = (x * 0x2C1B3C6D) & 0xFFFFFFFF
    x ^= x >> 12
    x &= 0x7FFFFFFF
    return x or 1


def main():
    t0 = time.monotonic()
    try:
        base_seed = int(os.environ.get("BENCH_SEED", "").strip() or DEFAULT_SEED)
    except ValueError:
        print("BENCH_SEED must be an integer", file=sys.stderr)
        return 2

    # Seed handed to the directed tests: BENCH_SEED itself when it fits a
    # positive 32-bit simulator integer, otherwise a value derived from it.
    dseed = base_seed if 0 < base_seed < 2 ** 31 else derive_seed(base_seed, 9999)

    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True)
    logs = BUILD / "logs"
    logs.mkdir()

    tests = []
    notes = []

    def record(name, seed, passed, started, detail=""):
        tests.append({"name": name, "seed": int(seed), "passed": bool(passed),
                      "elapsed_seconds": round(time.monotonic() - started, 3),
                      "detail": detail})
        print(f"{'PASS' if passed else 'FAIL'}  {name:34s} seed={seed}  {detail}", flush=True)

    tools = {
        "verilator": version(["verilator", "--version"]),
        "iverilog": version(["iverilog", "-V"]),
        "yosys": version(["yosys", "-V"]),
        "python": sys.version.split()[0],
    }
    srcs = rtl_sources()

    env = dict(os.environ)
    if shutil.which("ccache") is None and "OBJCACHE" not in env:
        # This Verilator build defaults to wrapping the C++ compiler in ccache;
        # an empty OBJCACHE makes its makefile call the compiler directly.
        env["OBJCACHE"] = ""

    def run_sim(tag, cmd_prefix, test, seed, scale, timeout):
        started = time.monotonic()
        rc, out = sh(cmd_prefix + [f"+TEST={test}", f"+SEED={seed}", f"+SCALE={scale}"], timeout)
        (logs / f"{tag}_{test}_{seed}.log").write_text(out)
        ok = (rc == 0 and f"TEST_PASS {test} seed={seed}" in out
              and "TB_ERROR" not in out and "TEST_FAIL" not in out)
        stats = re.search(r"STATS (.*)", out)
        err = re.search(r"TB_ERROR.*", out)
        detail = stats.group(1) if (ok and stats) else (err.group(0) if err else f"rc={rc}")
        record(f"{test}" if tag == "verilator" else f"{test}__{tag}", seed, ok, started, detail)

    # ------------------------------------------------------------ lint -------
    if tools["verilator"]:
        started = time.monotonic()
        rc, out = sh(["verilator", "--lint-only", "-Wall", "--top-module",
                      "axi4lite_to_apb4_bridge"] + srcs, 120)
        (logs / "lint.log").write_text(out)
        record("lint_verilator_wall", dseed, rc == 0 and "%Warning" not in out
               and "%Error" not in out, started, "verilator --lint-only -Wall on rtl/files.f")

    # ------------------------------------------------- Verilator regression --
    if not tools["verilator"]:
        started = time.monotonic()
        record("build_verilator", dseed, False, started, "verilator not found (required)")
    else:
        started = time.monotonic()
        obj = BUILD / "verilator"
        rc, out = sh(["verilator", "--binary", "--timing", "--assert", "-Wno-fatal",
                      "-Wno-BLKSEQ", "-Wno-WIDTH", "-Wno-ZERODLY", "-j", "4",
                      "--top-module", "tb_bridge", "--Mdir", str(obj)] + srcs + [str(TB)],
                     900, env)
        (logs / "build_verilator.log").write_text(out)
        binary = obj / "Vtb_bridge"
        built = rc == 0 and binary.exists()
        record("build_verilator", dseed, built, started,
               "testbench + RTL compiled" if built else out[-400:])
        if built:
            for test in DIRECTED:
                run_sim("verilator", [str(binary)], test, dseed, 1, 600)
            for ti, test in enumerate(RANDOM):
                for k in range(N_RANDOM_SEEDS):
                    run_sim("verilator", [str(binary)], test,
                            derive_seed(base_seed, 100 * ti + k), VERILATOR_SCALE, 900)

    # ---------------------------------- Icarus Verilog (4-state) cross-check --
    if tools["iverilog"] and shutil.which("vvp"):
        started = time.monotonic()
        vvp = BUILD / "tb_bridge.vvp"
        rc, out = sh(["iverilog", "-g2012", "-o", str(vvp)] + srcs + [str(TB)], 300)
        (logs / "build_iverilog.log").write_text(out)
        built = rc == 0 and vvp.exists()
        record("build_iverilog", dseed, built, started,
               "testbench + RTL compiled" if built else out[-400:])
        if built:
            for ti, test in enumerate(DIRECTED + RANDOM):
                seed = dseed if test in DIRECTED else derive_seed(base_seed, 5000 + ti)
                run_sim("iverilog", ["vvp", "-N", str(vvp)], test, seed, ICARUS_SCALE, 900)
    else:
        notes.append("iverilog/vvp not found: 4-state cross-check skipped (optional)")

    # ------------------------------------------------ public smoke test -------
    public = ROOT / "evaluator" / "public_check.py"
    if public.exists() and tools["verilator"]:
        started = time.monotonic()
        rc, out = sh([sys.executable, str(public), "T06", str(ROOT)], 600, env)
        (logs / "public_check.log").write_text(out)
        record("public_smoke_check", 20260925, rc == 0 and '"passed": true' in out, started,
               "evaluator/public_check.py T06 .")
    else:
        notes.append("evaluator/public_check.py not present: public smoke test skipped")

    # ------------------------------------------------ synthesizability --------
    if tools["yosys"]:
        started = time.monotonic()
        script = "; ".join([f"read_verilog -sv {s}" for s in srcs] + [
            "synth -top axi4lite_to_apb4_bridge -flatten", "check -assert", "stat"])
        rc, out = sh(["yosys", "-p", script], 600)
        (logs / "synth_yosys.log").write_text(out)
        latch = re.search(r"\$_?DLATCH|\$dlatch", out)
        cells = re.findall(r"^\s*(\d+)\s+cells\s*$", out, re.M)
        record("synth_yosys_generic", dseed, rc == 0 and not latch, started,
               f"yosys synth -flatten; check -assert; cells={cells[-1] if cells else '?'}")
    else:
        notes.append("yosys not found: synthesizability check skipped (optional)")

    # ------------------------- post-synthesis netlist simulation (4-state) -----
    if tools["yosys"] and tools["iverilog"] and shutil.which("vvp"):
        started = time.monotonic()
        netlist = BUILD / "netlist_yosys.v"
        script = "; ".join([f"read_verilog -sv {s}" for s in srcs] + [
            "synth -top axi4lite_to_apb4_bridge -flatten",
            "abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX,AOI3,OAI3,AOI4,OAI4",
            "dfflegalize -cell $_DFF_P_ x -cell $_DFF_PN0_ x", "opt_clean",
            f"write_verilog -noattr {netlist}"])
        rc, out = sh(["yosys", "-q", "-p", script], 600)
        vvp = BUILD / "tb_bridge_netlist.vvp"
        if rc == 0:
            rc, out2 = sh(["iverilog", "-g2012", "-o", str(vvp), str(netlist), str(TB)], 300)
            out += out2
        (logs / "build_netlist.log").write_text(out)
        built = rc == 0 and vvp.exists()
        record("build_netlist_yosys_iverilog", dseed, built, started,
               "gate-level netlist + testbench compiled" if built else out[-400:])
        if built:
            for ti, test in enumerate(DIRECTED + ["random_mixed", "random_knobs", "random_reset"]):
                seed = dseed if test in DIRECTED else derive_seed(base_seed, 7000 + ti)
                run_sim("netlist", ["vvp", "-N", str(vvp)], test, seed, ICARUS_SCALE, 900)
    else:
        notes.append("yosys and/or iverilog not found: post-synthesis simulation skipped (optional)")

    # ------------------------------------------------ formal (opt-in) ---------
    if os.environ.get("T06_FORMAL", "") == "1":
        started = time.monotonic()
        tools["sby"] = version(["sby", "--version"])
        rc, out = sh(["bash", str(ROOT / "verif" / "formal" / "run_formal.sh")], 1800)
        (logs / "formal.log").write_text(out)
        done = re.findall(r"DONE \((\w+)", out)
        record("formal_sby_prove_bmc_cover", dseed, rc == 0 and done == ["PASS"] * 3, started,
               "SymbiYosys: k-induction proof, BMC depth 60, cover")
    else:
        notes.append("formal check not run (opt-in: T06_FORMAL=1 ./run.sh, needs sby + yices)")

    # keep the logs, drop the bulky simulator objects
    shutil.rmtree(BUILD / "verilator", ignore_errors=True)

    passed = bool(tests) and all(t["passed"] for t in tests) and bool(tools["verilator"])
    result = {
        "task": "T06",
        "top": "axi4lite_to_apb4_bridge",
        "bench_seed": base_seed,
        "directed_seed": dseed,
        "default_bench_seed": DEFAULT_SEED,
        "passed": passed,
        "num_tests": len(tests),
        "num_failed": sum(not t["passed"] for t in tests),
        "tests": tests,
        "tool_versions": {k: v for k, v in tools.items() if v},
        "notes": notes,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }
    keys = [(t["name"], t["seed"]) for t in tests]
    assert len(keys) == len(set(keys)), "duplicate (name, seed) test instance"
    (ROOT / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{'ALL PASSED' if passed else 'FAILED'}: {len(tests) - result['num_failed']}/"
          f"{len(tests)} steps passed, BENCH_SEED={base_seed}, "
          f"{result['elapsed_seconds']} s -> results.json")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
