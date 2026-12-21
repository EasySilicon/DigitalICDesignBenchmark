#!/usr/bin/env python3
"""Self-checking regression driver for the T03 apb4_timer deliverable.

Builds the testbench (Verilator required, Icarus Verilog optional second
simulator), runs every (test, seed) instance and writes results.json.
Exit status is zero only if every build step and every test really passed.

Environment:
  BENCH_SEED   optional integer base seed (default 1). All test seeds are
               derived deterministically from it.
"""
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RTL = ROOT / "rtl"
VERIF = ROOT / "verif"
BUILD = ROOT / "build" / "run"
TOP_TB = "tb_apb4_timer"

DIRECTED = ["reg_access", "count_modes", "irq_w1c", "apb_protocol",
            "invalid_addr", "reset_async", "same_edge"]
RANDOM = ["random_apb", "random_pins", "random_collide", "random_reset"]
RANDOM_SEEDS_VERILATOR = 4      # derived seeds per random test
DEFAULT_BENCH_SEED = 1


def rtl_sources():
    out = []
    for raw in (RTL / "files.f").read_text().splitlines():
        entry = raw.strip()
        if entry and not entry.startswith("#"):
            out.append(str(RTL / entry))
    return out


def derive_seed(base, index):
    """Deterministic positive 31-bit seed derived from BENCH_SEED."""
    value = (base * 2654435761 + (index + 1) * 40503 + 12345) & 0x7FFFFFFF
    return value or 1


def tool_version(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        text = (out.stdout + out.stderr).strip().splitlines()
        return text[0].strip() if text else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return None


def run_cmd(cmd, log, timeout, env=None):
    start = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env=env, cwd=str(ROOT))
        text, code = proc.stdout + proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        text = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) \
            else (exc.stdout or "")
        text += "\nTIMEOUT\n"
        code = 124
    except OSError as exc:
        text, code = f"cannot execute: {exc}\n", 127
    Path(log).write_text(text)
    return code, text, time.monotonic() - start


def main():
    t_start = time.monotonic()
    try:
        bench_seed = int(os.environ.get("BENCH_SEED", "").strip() or str(DEFAULT_BENCH_SEED), 0)
    except ValueError:
        print("BENCH_SEED must be an integer", file=sys.stderr)
        return 2
    base = bench_seed & 0x7FFFFFFF

    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True)
    env = dict(os.environ)
    if shutil.which("ccache") is None:
        env["OBJCACHE"] = ""           # Verilator's makefile defaults to ccache

    versions = {
        "verilator": tool_version(["verilator", "--version"]),
        "iverilog": tool_version(["iverilog", "-V"]),
        "yosys": tool_version(["yosys", "-V"]),
        "python": sys.version.split()[0],
    }
    have_iverilog = versions["iverilog"] is not None and shutil.which("vvp") is not None
    have_yosys = versions["yosys"] is not None
    tests = []
    notes = []

    def record(name, seed, passed, elapsed, tool, detail=""):
        tests.append({"name": name, "seed": int(seed), "passed": bool(passed),
                      "elapsed_seconds": round(elapsed, 3), "tool": tool,
                      "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {name} seed={seed} ({elapsed:.2f}s) {detail}",
              flush=True)

    srcs = rtl_sources()
    tb = str(VERIF / "tb_apb4_timer.sv")

    if versions["verilator"] is None:
        record("build.verilator", base, False, 0.0, "verilator", "verilator not found")
        return finish(tests, versions, notes, bench_seed, t_start)

    # ---- lint of the RTL alone ------------------------------------------
    code, text, dt = run_cmd(["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME",
                              "--top-module", "apb4_timer", *srcs],
                             BUILD / "lint.log", 300, env)
    warn = len(re.findall(r"%Warning", text))
    record("lint.verilator", base, code == 0 and warn == 0, dt, "verilator",
           f"{warn} warnings")

    # ---- builds -----------------------------------------------------------
    vdir = BUILD / "verilator"
    jobs = str(min(8, os.cpu_count() or 1))
    code, text, dt = run_cmd(
        ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal", "-j", jobs,
         "--top-module", TOP_TB, "--Mdir", str(vdir),
         "-MAKEFLAGS", "OPT_FAST=-O1 OPT_SLOW=-O0",
         *srcs, tb, "-o", "tb"],
        BUILD / "build_verilator.log", 1500, env)
    vbin = vdir / "tb"
    v_ok = code == 0 and vbin.exists()
    record("build.verilator", base, v_ok, dt, "verilator")

    i_ok = False
    vvp = BUILD / "tb.vvp"
    if have_iverilog:
        code, text, dt = run_cmd(["iverilog", "-g2012", "-o", str(vvp), *srcs, tb],
                                 BUILD / "build_iverilog.log", 600, env)
        i_ok = code == 0 and vvp.exists()
        record("build.iverilog", base, i_ok, dt, "iverilog")
    else:
        notes.append("iverilog/vvp not found: second-simulator runs skipped")

    # ---- gate-level netlist (optional: needs yosys + iverilog) --------------
    g_ok = False
    gl_v = BUILD / "apb4_timer_gl.v"
    gl_vvp = BUILD / "tb_gl.vvp"
    if have_yosys and have_iverilog:
        script = (f"read_verilog -sv {' '.join(srcs)}; synth -top apb4_timer -flatten; "
                  f"opt_clean -purge; write_verilog -noattr {gl_v}")
        code, text, dt = run_cmd(["yosys", "-q", "-p", script], BUILD / "build_gls_yosys.log",
                                 900, env)
        if code == 0 and gl_v.exists():
            code, text, dt2 = run_cmd(["iverilog", "-g2012", "-o", str(gl_vvp), str(gl_v), tb],
                                      BUILD / "build_gls_iverilog.log", 600, env)
            dt += dt2
        g_ok = code == 0 and gl_vvp.exists()
        record("build.gate_level", base, g_ok, dt, "yosys+iverilog")
    else:
        notes.append("yosys and/or iverilog not found: gate-level simulation skipped")

    # ---- simulation instances ---------------------------------------------
    plan = []                           # (name, seed, cmd, tool)
    if v_ok:
        for t in DIRECTED:
            plan.append((t, base, [str(vbin), f"+TEST={t}", f"+SEED={base}"], "verilator"))
        for t in RANDOM:
            for i in range(RANDOM_SEEDS_VERILATOR):
                s = derive_seed(base, i)
                plan.append((t, s, [str(vbin), f"+TEST={t}", f"+SEED={s}"], "verilator"))
    if i_ok:
        for t in DIRECTED:
            plan.append((f"icarus.{t}", base,
                         ["vvp", "-N", str(vvp), f"+TEST={t}", f"+SEED={base}"], "iverilog"))
        s = derive_seed(base, RANDOM_SEEDS_VERILATOR)
        for t in RANDOM:
            plan.append((f"icarus.{t}", s,
                         ["vvp", "-N", str(vvp), f"+TEST={t}", f"+SEED={s}"], "iverilog"))

    if g_ok:
        for t in DIRECTED:
            plan.append((f"gls.{t}", base,
                         ["vvp", "-N", str(gl_vvp), f"+TEST={t}", f"+SEED={base}"],
                         "yosys+iverilog"))
        s = derive_seed(base, RANDOM_SEEDS_VERILATOR + 1)
        for t in ("random_collide", "random_reset"):
            plan.append((f"gls.{t}", s,
                         ["vvp", "-N", str(gl_vvp), f"+TEST={t}", f"+SEED={s}"],
                         "yosys+iverilog"))

    def run_one(item):
        name, seed, cmd, tool = item
        log = BUILD / f"sim_{name}_{seed}.log"
        code, text, dt = run_cmd(cmd, log, 1200, env)
        test = name.split(".")[-1]
        ok = (code == 0
              and f"TB_RESULT PASS test={test} seed={seed}" in text
              and "TB_RESULT FAIL" not in text
              and "ERROR" not in text)
        stats = re.search(r"TB_STATS .*", text)
        detail = ""
        if stats:
            m = re.search(r"cycles=(\d+) checks=(\d+)", stats.group(0))
            if m:
                detail = f"cycles={m.group(1)} checks={m.group(2)}"
        if not ok:
            detail += f" exit={code} log={log.relative_to(ROOT)}"
        return name, seed, ok, dt, tool, detail.strip()

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        for res in pool.map(run_one, plan):
            record(*res)

    # ---- synthesizability sanity check (optional tool) ---------------------
    if have_yosys:
        script = (f"read_verilog -sv {' '.join(srcs)}; hierarchy -check -top apb4_timer; "
                  "proc; opt -full; check -assert; synth -top apb4_timer -flatten; "
                  "check -assert; stat")
        code, text, dt = run_cmd(["yosys", "-q", "-l", str(BUILD / "yosys_synth.log"),
                                  "-p", script], BUILD / "yosys_stdout.log", 900, env)
        log_text = (BUILD / "yosys_synth.log").read_text() if (BUILD / "yosys_synth.log").exists() else text
        final = log_text.rsplit("Printing statistics", 1)[-1]   # last stat only
        latch = re.search(r"DLATCH|dlatch", final) is not None
        flops = sum(int(n) for n in re.findall(r"^\s*(\d+)\s+\$_(?:S?DFF|ALDFF|DFFSR)[A-Z0-9_]*\s*$",
                                               final, re.M))
        ok = code == 0 and not latch and flops == 68
        record("synth.yosys_sanity", base, ok, dt, "yosys",
               f"flops={flops} latches={'yes' if latch else 'no'}")
        # formal equivalence of the delivered RTL against the behavioural
        # baseline written from the specification (syn/apb4_timer_baseline.sv)
        if (ROOT / "syn" / "equiv.ys").exists():
            code, text, dt = run_cmd(["yosys", "-q", "-l", str(BUILD / "equiv.log"),
                                      "syn/equiv.ys"], BUILD / "equiv_stdout.log", 900, env)
            log_text = (BUILD / "equiv.log").read_text() if (BUILD / "equiv.log").exists() else ""
            ok = code == 0 and "Equivalence successfully proven!" in log_text
            m = re.search(r"Of those cells (\d+) are proven and (\d+) are unproven", log_text)
            record("formal.equiv_vs_baseline", base, ok, dt, "yosys",
                   f"proven={m.group(1)} unproven={m.group(2)}" if m else "")
    else:
        notes.append("yosys not found: synthesis sanity check and formal equivalence skipped")

    return finish(tests, versions, notes, bench_seed, t_start)


def finish(tests, versions, notes, bench_seed, t_start):
    keys = [(t["name"], t["seed"]) for t in tests]
    unique = len(keys) == len(set(keys))
    sims = [t for t in tests if t["tool"] == "verilator" and not t["name"].startswith(("build", "lint"))]
    passed = bool(tests) and bool(sims) and unique and all(t["passed"] for t in tests)
    result = {
        "task": "T03",
        "top": "apb4_timer",
        "bench_seed": bench_seed,
        "passed": passed,
        "num_tests": len(tests),
        "num_passed": sum(t["passed"] for t in tests),
        "num_failed": sum(not t["passed"] for t in tests),
        "tests": tests,
        "tool_versions": {k: v for k, v in versions.items() if v is not None},
        "notes": notes,
        "elapsed_seconds": round(time.monotonic() - t_start, 3),
    }
    (ROOT / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{'ALL TESTS PASSED' if passed else 'FAILURE'}: "
          f"{result['num_passed']}/{result['num_tests']} passed, "
          f"BENCH_SEED={bench_seed}, {result['elapsed_seconds']}s; wrote results.json")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
