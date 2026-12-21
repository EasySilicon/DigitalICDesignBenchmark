#!/usr/bin/env python3
"""T07 self-test driver: builds the testbench, runs every test, writes results.json.

Invoked by run.sh.  Deterministic for a given BENCH_SEED (default 20260925).
Exit status 0 only if every executed test passed and at least one simulator ran.
"""
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SEED = 20260925
TOP = "direct_mapped_writeback_cache"

DIRECTED = ["ac38_hits", "ac39_clean_miss", "ac40_dirty_evict", "ac41_strobes",
            "ac42_backpressure", "ac43_reset_latency"]
# (test name, number of derived seeds)
RANDOM = [("random_nostall", 1), ("random_mild", 1), ("random_cpu_stall", 1),
          ("random_mem_stall", 1), ("random_all_stall", 1), ("random_same_cycle", 1),
          ("random_mixed", 3)]


def rtl_sources():
    rtl = os.path.join(ROOT, "rtl")
    out = []
    for line in open(os.path.join(rtl, "files.f")).read().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(os.path.join(rtl, line))
    return out


def sh(cmd, timeout, log=None, env=None):
    """Run a command, return (returncode, combined output)."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, env=env, cwd=ROOT)
        rc, out = p.returncode, p.stdout
    except subprocess.TimeoutExpired as exc:
        rc, out = 124, (exc.stdout or "") + "\nTIMEOUT\n"
        if isinstance(out, bytes):
            out = out.decode(errors="replace")
    except OSError as exc:
        rc, out = 127, f"{exc}\n"
    if log:
        with open(log, "w") as f:
            f.write("$ " + " ".join(cmd) + "\n" + out)
    return rc, out


def version(cmd):
    if shutil.which(cmd[0]) is None:
        return None
    rc, out = sh(cmd, 60)
    lines = [l for l in out.splitlines() if l.strip()]
    return lines[0].strip() if lines else f"(exit {rc})"


def main() -> int:
    t0 = time.monotonic()
    seed_txt = os.environ.get("BENCH_SEED", "").strip()
    try:
        bench_seed = int(seed_txt, 0) if seed_txt else DEFAULT_SEED
    except ValueError:
        print(f"run.sh: BENCH_SEED='{seed_txt}' is not an integer", file=sys.stderr)
        return 2
    sim_seed = bench_seed & 0x7FFFFFFF      # passed to the simulators (+SEED=)

    build = os.path.join(ROOT, "build")
    shutil.rmtree(build, ignore_errors=True)
    os.makedirs(os.path.join(build, "logs"))
    srcs = rtl_sources()
    tb = os.path.join(ROOT, "verif", "tb_cache.sv")

    env = dict(os.environ)
    if shutil.which("ccache") is None:
        # this Verilator install defaults to "ccache g++"; fall back to plain g++
        env["OBJCACHE"] = ""

    tool_versions = {
        "iverilog": version(["iverilog", "-V"]),
        "verilator": version(["verilator", "--version"]),
        "yosys": version(["yosys", "-V"]),
        "python": sys.version.split()[0],
    }
    tests = []      # result records
    skipped = []

    def record(name, seed, passed, elapsed, detail=""):
        tests.append({"name": name, "seed": int(seed), "passed": bool(passed),
                      "elapsed_seconds": round(elapsed, 3), "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {name} seed={seed} ({elapsed:.1f}s) {detail}",
              flush=True)

    # ------------------------------------------------------------ builds
    sims = {}       # name -> command prefix
    builders = []
    if tool_versions["iverilog"]:
        vvp = os.path.join(build, "tb_cache.vvp")
        builders.append(("iverilog", ["iverilog", "-g2012", "-o", vvp, *srcs, tb],
                         ["vvp", "-n", vvp]))
    else:
        skipped.append({"name": "iverilog.*", "reason": "iverilog not installed"})
    if tool_versions["verilator"]:
        mdir = os.path.join(build, "verilator")
        builders.append(("verilator",
                         ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal",
                          "-j", "8", "--top-module", "tb_cache", "--Mdir", mdir, *srcs, tb],
                         [os.path.join(mdir, "Vtb_cache")]))
    else:
        skipped.append({"name": "verilator.*", "reason": "verilator not installed"})

    def do_build(item):
        name, cmd, runner = item
        t = time.monotonic()
        rc, out = sh(cmd, 900, os.path.join(build, "logs", f"{name}.build.log"), env)
        return name, rc, time.monotonic() - t, runner

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futures = [ex.submit(do_build, b) for b in builders]
        lint_future = None
        if tool_versions["verilator"]:
            lint_future = ex.submit(
                sh, ["verilator", "--lint-only", "-Wall", "--top-module", TOP, *srcs], 300,
                os.path.join(build, "logs", "verilator.lint.log"), env)
            lint_t = time.monotonic()
        synth_future = None
        if tool_versions["yosys"]:
            script = ("read_verilog -sv " + " ".join(srcs) + f"; synth -top {TOP} -flatten; "
                      "check -assert; select -assert-none t:$dlatch t:$_DLATCH_*_ ; stat")
            synth_future = ex.submit(sh, ["yosys", "-q", "-p", script], 600,
                                     os.path.join(build, "logs", "yosys.synth.log"), env)
            synth_t = time.monotonic()
        for f in futures:
            name, rc, dt, runner = f.result()
            record(f"{name}.build", bench_seed, rc == 0, dt, "" if rc == 0 else f"exit {rc}")
            if rc == 0:
                sims[name] = runner
        if lint_future:
            rc, out = lint_future.result()
            record("verilator.lint_rtl", bench_seed, rc == 0 and "%Warning" not in out,
                   time.monotonic() - lint_t)
        else:
            skipped.append({"name": "verilator.lint_rtl", "reason": "verilator not installed"})
        if synth_future:
            rc, out = synth_future.result()
            record("yosys.synth_check", bench_seed, rc == 0, time.monotonic() - synth_t,
                   "flattened synth, check -assert, no latches" if rc == 0 else f"exit {rc}")
        else:
            skipped.append({"name": "yosys.synth_check", "reason": "yosys not installed"})

    # ------------------------------------------------- gate-level netlist build
    # yosys generic-gate netlist of the RTL, simulated 4-state with Icarus
    # (catches synthesis/simulation mismatches and X-propagation problems).
    if tool_versions["yosys"] and tool_versions["iverilog"]:
        t = time.monotonic()
        netlist = os.path.join(build, "netlist_generic.v")
        script = ("read_verilog -sv " + " ".join(srcs) + f"; synth -top {TOP} -flatten; "
                  "abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX,AOI3,OAI3,AOI4,OAI4; "
                  f"opt_clean; check -assert; write_verilog -noattr {netlist}")
        rc, out = sh(["yosys", "-q", "-p", script], 600,
                     os.path.join(build, "logs", "gatesim.synth.log"), env)
        if rc == 0:
            gvvp = os.path.join(build, "tb_cache_gate.vvp")
            rc, out = sh(["iverilog", "-g2012", "-o", gvvp, netlist, tb], 600,
                         os.path.join(build, "logs", "gatesim.build.log"), env)
            if rc == 0:
                sims["gatesim"] = ["vvp", "-n", gvvp]
        record("gatesim.build", bench_seed, rc == 0, time.monotonic() - t,
               "yosys generic-gate netlist + iverilog" if rc == 0 else f"exit {rc}")
    else:
        skipped.append({"name": "gatesim.*", "reason": "needs yosys and iverilog"})

    # ------------------------------------------------------------ simulations
    jobs = []
    for sim, runner in sims.items():
        for t in DIRECTED:
            jobs.append((sim, runner, t, sim_seed))
        for t, n in RANDOM:
            if sim == "gatesim":
                continue            # netlist regression: directed tests only (speed)
            for k in range(n):
                jobs.append((sim, runner, t, (sim_seed + 1 + k) & 0x7FFFFFFF))

    def do_sim(job):
        sim, runner, test, seed = job
        t = time.monotonic()
        log = os.path.join(build, "logs", f"{sim}.{test}.{seed}.log")
        rc, out = sh([*runner, f"+TEST={test}", f"+SEED={seed}"], 1200, log, env)
        ok = (rc == 0 and f"TEST_PASS {test} seed={seed}" in out
              and "TB_ERROR" not in out and "TEST_FAIL" not in out)
        stats = " ".join(re.findall(r"(?:req|hit|miss_clean|miss_dirty|resets|max_hit_latency)=\d+", out))
        return sim, test, seed, ok, time.monotonic() - t, stats if ok else f"exit {rc}; see {log}"

    workers = max(1, min(12, (os.cpu_count() or 2)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for sim, test, seed, ok, dt, detail in ex.map(do_sim, jobs):
            record(f"{sim}.{test}", seed, ok, dt, detail)

    # ------------------------------------------------------------ public smoke
    public = os.path.join(ROOT, "evaluator", "public_check.py")
    if os.path.isfile(public) and tool_versions["verilator"]:
        t = time.monotonic()
        rc, out = sh([sys.executable, public, "T07", ROOT, "--seed", str(sim_seed)], 600,
                     os.path.join(build, "logs", "public_smoke.log"), env)
        record("public_smoke", bench_seed, rc == 0 and '"passed": true' in out,
               time.monotonic() - t)
    else:
        skipped.append({"name": "public_smoke",
                        "reason": "evaluator/public_check.py or verilator not available"})

    rtl_sims = [s for s in sims if s != "gatesim"]
    all_ok = bool(rtl_sims) and all(t["passed"] for t in tests)
    if not rtl_sims:
        print("run.sh: no simulator could be built (need iverilog or verilator)", file=sys.stderr)
    keys = [(t["name"], t["seed"]) for t in tests]
    assert len(keys) == len(set(keys)), "duplicate (name, seed)"
    result = {
        "task": "T07",
        "bench_seed": bench_seed,
        "default_bench_seed": DEFAULT_SEED,
        "passed": all_ok,
        "num_tests": len(tests),
        "num_failed": sum(not t["passed"] for t in tests),
        "tests": tests,
        "skipped": skipped,
        "tool_versions": {k: v for k, v in tool_versions.items() if v},
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }
    with open(os.path.join(ROOT, "results.json"), "w") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(f"{'ALL TESTS PASSED' if all_ok else 'FAILURES PRESENT'}: "
          f"{result['num_tests'] - result['num_failed']}/{result['num_tests']} passed, "
          f"{len(skipped)} skipped, {result['elapsed_seconds']}s, results.json written")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
