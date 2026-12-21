#!/usr/bin/env python3
"""Regression driver for the T02 synchronous FIFO (invoked by ../run.sh).

Builds and runs verif/tb_fifo.sv for all six WIDTH/DEPTH combinations with
Verilator (and Icarus Verilog as an optional second simulator), runs the
mutation check (the testbench must FAIL on every broken FIFO in
verif/mutants/), a Yosys structural check (no latches, exact storage budget),
a post-synthesis simulation of the Yosys netlist, and writes results.json. Standard library only; nothing is downloaded.
"""
import concurrent.futures as cf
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
VERIF = ROOT / "verif"
BUILD = ROOT / "build" / "run"
CONFIGS = [(w, d) for w in (8, 32) for d in (3, 8, 16)]
NTXN = 100000            # accepted random writes per Verilator simulation (>= 100k)
NTXN_XSIM = 20000        # shorter run used for the Icarus cross-simulation
EXPECTED_TESTS = 14      # TEST_RESULT lines printed by tb_fifo per simulation
MUTANTS = {
    1: "reject_full_replacement",
    2: "undersized_capacity",
    3: "power_of_two_wrap",
    4: "overwrite_stalled_head",
    5: "fall_through_when_empty",
    6: "synchronous_reset",
    7: "oversized_capacity",
    8: "stale_data_after_reset",
}


def sh(cmd, cwd=None, timeout=900, env=None):
    """Run a command, never raise: returns (returncode, combined output)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, text=True, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        return p.returncode, p.stdout
    except subprocess.TimeoutExpired as exc:
        return 124, "TIMEOUT after %ss: %s\n%s" % (timeout, " ".join(map(str, cmd)), exc.stdout or "")
    except OSError as exc:
        return 127, "cannot execute %s: %s" % (cmd[0], exc)


def rtl_sources():
    out = []
    for line in (RTL_DIR / "files.f").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(str(RTL_DIR / line))
    return out


def tool_version(cmd):
    if shutil.which(cmd[0]) is None:
        return "not found"
    rc, out = sh(cmd, timeout=60)
    out = out.strip().splitlines()
    return out[0].strip() if out else "unknown (rc=%d)" % rc


def build_env():
    env = dict(os.environ)
    # Verilator's makefile defaults to "ccache" as compiler wrapper; fall back
    # to a plain compiler invocation when ccache is not installed.
    if shutil.which("ccache") is None:
        env["OBJCACHE"] = ""
    return env


def verilate(tag, sources, width, depth, defines=()):
    bdir = BUILD / tag
    bdir.mkdir(parents=True, exist_ok=True)
    cmd = ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal", "-j", "2",
           "-GWIDTH=%d" % width, "-GDEPTH=%d" % depth, "--top-module", "tb_fifo",
           "--Mdir", str(bdir / "obj")]
    cmd += ["-D%s" % d for d in defines]
    cmd += list(sources) + [str(VERIF / "tb_fifo.sv")]
    rc, out = sh(cmd, env=build_env())
    (bdir / "build.log").write_text(out)
    return rc, bdir / "obj" / "Vtb_fifo"


def run_sim(cmd, logfile):
    t0 = time.monotonic()
    rc, out = sh(cmd, timeout=1200)
    logfile.write_text(out)
    per_test = dict(re.findall(r"^TEST_RESULT name=(\S+) status=(PASS|FAIL)$", out, re.M))
    final = re.findall(r"^TB_RESULT (PASS|FAIL)(.*)$", out, re.M)
    ok = (rc == 0 and len(final) == 1 and final[0][0] == "PASS"
          and len(per_test) == EXPECTED_TESTS and all(v == "PASS" for v in per_test.values()))
    summary = (final[0][0] + final[0][1]) if final else "no TB_RESULT line (rc=%d)" % rc
    return ok, per_test, summary, round(time.monotonic() - t0, 3)


def job_verilator(width, depth, seeds):
    """All tests of one configuration under Verilator."""
    cfg = "W%d_D%d" % (width, depth)
    tests = []
    rc, binary = verilate("vl_" + cfg, rtl_sources(), width, depth)
    tests.append({"name": "verilator.%s.compile" % cfg, "passed": rc == 0, "seed": seeds[0]})
    if rc != 0:
        return tests, {}
    summaries = {}
    for seed in seeds:
        ok, per_test, summary, secs = run_sim(
            [str(binary), "+SEED=%d" % seed, "+NTXN=%d" % NTXN],
            BUILD / ("vl_" + cfg) / ("sim_seed%d.log" % seed))
        summaries[seed] = summary
        for name, status in per_test.items():
            tests.append({"name": "verilator.%s.%s" % (cfg, name), "passed": status == "PASS",
                          "seed": seed})
        tests.append({"name": "verilator.%s.simulation" % cfg, "passed": ok, "seed": seed,
                      "detail": summary, "seconds": secs})
    # short run with the Icarus stimulus length, used only for the cross-sim compare
    _, _, xsum, _ = run_sim([str(binary), "+SEED=%d" % seeds[0], "+NTXN=%d" % NTXN_XSIM],
                            BUILD / ("vl_" + cfg) / "sim_xsim.log")
    summaries["xsim"] = xsum
    return tests, summaries


def job_iverilog(width, depth, seed):
    cfg = "W%d_D%d" % (width, depth)
    bdir = BUILD / ("iv_" + cfg)
    bdir.mkdir(parents=True, exist_ok=True)
    vvp = bdir / "tb.vvp"
    rc, out = sh(["iverilog", "-g2012", "-P", "tb_fifo.WIDTH=%d" % width,
                  "-P", "tb_fifo.DEPTH=%d" % depth, "-s", "tb_fifo", "-o", str(vvp)]
                 + rtl_sources() + [str(VERIF / "tb_fifo.sv")])
    (bdir / "build.log").write_text(out)
    tests = [{"name": "iverilog.%s.compile" % cfg, "passed": rc == 0, "seed": seed}]
    if rc != 0:
        return tests, None
    ok, per_test, summary, secs = run_sim(
        ["vvp", "-n", str(vvp), "+SEED=%d" % seed, "+NTXN=%d" % NTXN_XSIM], bdir / "sim.log")
    for name, status in per_test.items():
        tests.append({"name": "iverilog.%s.%s" % (cfg, name), "passed": status == "PASS",
                      "seed": seed})
    tests.append({"name": "iverilog.%s.simulation" % cfg, "passed": ok, "seed": seed,
                  "detail": summary, "seconds": secs})
    return tests, summary


def job_mutants(seed):
    """Mutation check. One binary; the bug is selected with +MUTANT=<n>.
    The testbench must pass the unmutated model (n=0) and must report a
    failure for every deliberately broken FIFO."""
    tests = []
    rc, binary = verilate("mutants", [str(VERIF / "mutants" / "fifo_mutant.sv")], 8, 3)
    if rc != 0:
        return [{"name": "mutation.compile", "passed": False, "seed": seed}]
    ok, _, summary, _ = run_sim([str(binary), "+SEED=%d" % seed, "+NTXN=5000", "+MUTANT=0"],
                                BUILD / "mutants" / "sim_m0.log")
    tests.append({"name": "mutation.m0_unmutated_model_passes", "passed": ok, "seed": seed,
                  "detail": summary})
    for idx in sorted(MUTANTS):
        ok, per_test, summary, _ = run_sim(
            [str(binary), "+SEED=%d" % seed, "+NTXN=5000", "+MUTANT=%d" % idx],
            BUILD / "mutants" / ("sim_m%d.log" % idx))
        failed = sorted(k for k, v in per_test.items() if v == "FAIL")
        detected = (not ok) and summary.startswith("FAIL") and len(failed) > 0
        tests.append({"name": "mutation.m%d_%s_detected" % (idx, MUTANTS[idx]),
                      "passed": detected, "seed": seed,
                      "detail": "testbench verdict: %s; failing tests: %s"
                                % (summary.split(" ")[0], ",".join(failed))})
    return tests


def job_yosys(width, depth, seed):
    """Synthesizability + structural budget: no latches, exactly DEPTH*WIDTH
    payload flops plus 2*clog2(DEPTH)+2 control flops."""
    cfg = "W%d_D%d" % (width, depth)
    bdir = BUILD / ("ys_" + cfg)
    bdir.mkdir(parents=True, exist_ok=True)
    script = "; ".join(
        ["read_verilog -sv %s" % s for s in rtl_sources()] +
        ["chparam -set WIDTH %d -set DEPTH %d synchronous_fifo" % (width, depth),
         "hierarchy -check -top synchronous_fifo", "synth -top synchronous_fifo -flatten",
         "check -assert", "stat",
         "rename synchronous_fifo synchronous_fifo_netlist",
         "write_verilog -noattr %s" % (bdir / "netlist.v")])
    rc, out = sh(["yosys", "-p", script])
    (bdir / "yosys.log").write_text(out)
    name = "yosys.%s.synth_no_latch_storage_budget" % cfg
    if rc != 0:
        return [{"name": name, "passed": False, "seed": seed, "detail": "yosys rc=%d" % rc}]
    last = out[out.rfind("Number of cells") if "Number of cells" in out else 0:]
    idx = [m.start() for m in re.finditer(r"^\s*\d+\s+cells$", out, re.M)]
    last = out[idx[-1]:] if idx else out
    cells = {t: int(n) for n, t in re.findall(r"^\s*(\d+)\s+(\$_\w+_)\s*$", last, re.M)}
    flops = sum(n for t, n in cells.items() if "DFF" in t)
    latches = sum(n for t, n in cells.items() if "LATCH" in t or "SR_" in t)
    aw = max(1, (depth - 1).bit_length())
    budget = depth * width + 2 * aw + 2
    ok = bool(idx) and latches == 0 and flops == budget
    tests = [{"name": name, "passed": ok, "seed": seed,
              "detail": "flops=%d (expected %d = %dx%d payload + %d control), latches=%d"
                        % (flops, budget, depth, width, 2 * aw + 2, latches)}]
    # Post-synthesis simulation: the same testbench on the Yosys gate netlist.
    gname = "gatesim.%s.yosys_netlist_simulation" % cfg
    if shutil.which("verilator") is None:
        return tests
    wrapper = bdir / "netlist_wrapper.sv"
    wrapper.write_text(
        "`timescale 1ns/1ps\n"
        "// parameter-compatible shell around the fixed-parameter Yosys netlist\n"
        "module synchronous_fifo #(parameter int WIDTH = %d, parameter int DEPTH = %d) (\n"
        "  input  logic clk, input logic rst_n, input logic in_valid, output logic in_ready,\n"
        "  input  logic [WIDTH-1:0] in_data, output logic out_valid, input logic out_ready,\n"
        "  output logic [WIDTH-1:0] out_data);\n"
        "  synchronous_fifo_netlist u (.clk(clk), .rst_n(rst_n), .in_valid(in_valid),\n"
        "    .in_ready(in_ready), .in_data(in_data), .out_valid(out_valid),\n"
        "    .out_ready(out_ready), .out_data(out_data));\n"
        "endmodule\n" % (width, depth))
    rc, binary = verilate("gl_" + cfg, [str(bdir / "netlist.v"), str(wrapper)], width, depth)
    if rc != 0:
        tests.append({"name": gname, "passed": False, "seed": seed,
                      "detail": "netlist did not compile"})
        return tests
    gok, _, summary, secs = run_sim([str(binary), "+SEED=%d" % seed, "+NTXN=%d" % NTXN],
                                    BUILD / ("gl_" + cfg) / "sim.log")
    tests.append({"name": gname, "passed": gok, "seed": seed, "detail": summary, "seconds": secs})
    return tests


def job_public_smoke(width, depth, seed):
    """Optional: the supplied public smoke test (unmodified), if present."""
    script = ROOT / "evaluator" / "public_check.py"
    rc, out = sh([sys.executable, str(script), "T02", str(ROOT), "--seed", str(seed),
                  "--width", str(width), "--depth", str(depth)], env=build_env())
    cfg = "W%d_D%d" % (width, depth)
    (BUILD / ("public_%s.log" % cfg)).write_text(out)
    return [{"name": "public_smoke.%s" % cfg, "passed": rc == 0 and '"passed": true' in out,
             "seed": seed}]


def main():
    t0 = time.monotonic()
    raw = os.environ.get("BENCH_SEED", "").strip()
    try:
        base_seed = int(raw, 0) if raw else 1
    except ValueError:
        print("BENCH_SEED must be an integer, got %r" % raw)
        return 2
    seed_a = base_seed & 0x7FFFFFFF
    seed_b = (base_seed * 1000003 + 12345) & 0x7FFFFFFF      # derived second seed
    if seed_b == seed_a:
        seed_b = (seed_a + 1) & 0x7FFFFFFF

    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True, exist_ok=True)

    versions = {
        "verilator": tool_version(["verilator", "--version"]),
        "iverilog": tool_version(["iverilog", "-V"]),
        "yosys": tool_version(["yosys", "-V"]),
        "python": sys.version.split()[0],
    }
    have = {k: v != "not found" for k, v in versions.items()}
    tests, skipped, notes = [], [], []

    if not have["verilator"]:
        tests.append({"name": "verilator.available", "passed": False, "seed": seed_a,
                      "detail": "verilator is required for the primary regression"})
    workers = max(2, min(16, os.cpu_count() or 2))
    vl_summ, iv_summ = {}, {}
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {}
        if have["verilator"]:
            for w, d in CONFIGS:
                futs[pool.submit(job_verilator, w, d, (seed_a, seed_b))] = ("vl", w, d)
            futs[pool.submit(job_mutants, seed_a)] = ("mut", 0, 0)
            if (ROOT / "evaluator" / "public_check.py").is_file() and \
               (ROOT / "evaluator" / "public" / "tb_T02.sv").is_file():
                for w, d in CONFIGS:
                    futs[pool.submit(job_public_smoke, w, d, seed_a)] = ("pub", w, d)
            else:
                skipped.append("public_smoke (evaluator/public_check.py not present)")
        if have["iverilog"] and shutil.which("vvp"):
            for w, d in CONFIGS:
                futs[pool.submit(job_iverilog, w, d, seed_a)] = ("iv", w, d)
        else:
            skipped.append("iverilog cross-simulation (iverilog/vvp not found)")
        if have["yosys"]:
            for w, d in CONFIGS:
                futs[pool.submit(job_yosys, w, d, seed_a)] = ("ys", w, d)
        else:
            skipped.append("yosys structural check (yosys not found)")
        for fut in cf.as_completed(futs):
            kind, a, b = futs[fut]
            try:
                res = fut.result()
            except Exception as exc:  # a crashed job is a failed test, never a pass
                tests.append({"name": "driver.%s_%s_%s" % (kind, a, b), "passed": False,
                              "seed": seed_a, "detail": "driver exception: %r" % (exc,)})
                continue
            if kind == "vl":
                tests.extend(res[0]); vl_summ[(a, b)] = res[1].get("xsim")
            elif kind == "iv":
                tests.extend(res[0]); iv_summ[(a, b)] = res[1]
            else:
                tests.extend(res)

    # Both simulators run the same seeded stimulus: their final summaries
    # (transaction and check counts) must be identical.
    for (w, d), s_iv in sorted(iv_summ.items()):
        s_vl = vl_summ.get((w, d))
        if s_iv is not None and s_vl is not None:
            tests.append({"name": "cross_sim.W%d_D%d.verilator_iverilog_agree" % (w, d),
                          "passed": s_iv == s_vl, "seed": seed_a,
                          "detail": "verilator: %s | iverilog: %s" % (s_vl, s_iv)})

    tests.sort(key=lambda t: (t["name"], t["seed"]))
    keys = [(t["name"], t["seed"]) for t in tests]
    unique = len(keys) == len(set(keys))
    n_fail = sum(1 for t in tests if not t["passed"])
    passed = bool(tests) and n_fail == 0 and unique and have["verilator"]
    results = {
        "task": "T02",
        "top_module": "synchronous_fifo",
        "passed": passed,
        "bench_seed": base_seed,
        "derived_seeds": [seed_a, seed_b],
        "random_accepted_writes_per_simulation": NTXN,
        "random_accepted_writes_iverilog_cross_sim": NTXN_XSIM,
        "num_tests": len(tests),
        "num_failed": n_fail,
        "tests": tests,
        "skipped": skipped,
        "tool_versions": versions,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }
    (ROOT / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    for t in tests:
        if not t["passed"]:
            print("FAIL %s seed=%d %s" % (t["name"], t["seed"], t.get("detail", "")))
    for s in skipped:
        print("SKIPPED %s" % s)
    if not unique:
        print("FAIL duplicate (name, seed) test instances")
    print("T02 regression: %d tests, %d failed, seed=%d, %.1fs -> %s"
          % (len(tests), n_fail, base_seed, results["elapsed_seconds"],
             "PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
