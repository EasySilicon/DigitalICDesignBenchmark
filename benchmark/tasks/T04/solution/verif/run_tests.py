#!/usr/bin/env python3
"""Self-test driver for the T04 round-robin stream arbiter.

Invoked by ../run.sh.  Compiles and runs verif/tb_rr_arb.sv against the RTL in
rtl/files.f for N in {4,8} x WIDTH in {8,32} with every available simulator
(Verilator and/or Icarus Verilog), qualifies the testbench against the mutants
in verif/mutants/, lints the RTL, runs a Yosys structural check and a Yosys SAT equivalence proof
against verif/formal/rr_arb_ref.sv when Yosys is installed, and writes
results.json.  Exit status is zero only if everything
that ran passed and at least one simulator was available.

Environment:
  BENCH_SEED   optional integer, default 1.  All test seeds derive from it.
  T04_JOBS        optional parallelism (default: min(8, cpu count)).
  T04_KEEP_BUILD  optional; if set, simulator objects are kept in build/.
"""

from __future__ import annotations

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
BUILD = ROOT / "build"
TB = VERIF / "tb_rr_arb.sv"
MUTANT_SRC = VERIF / "mutants" / "rr_arb_mutant.sv"
TOP = "tb_rr_arb"

CONFIGS = [(4, 8), (4, 32), (8, 8), (8, 32)]
SEEDS_PER_CONFIG = {"verilator": 3, "iverilog": 1}
EXPECTED_TB_TESTS = [
    "reset_idle", "select_exhaustive_ac21", "stall_exhaustive_ac24",
    "pointer_only_on_handshake_ac22", "all_valid_no_stall_ac22_ac25",
    "all_valid_backpressure_ac25", "stall_1_to_30_ac24", "data_patterns_ac23",
    "out_ready_never", "reset_async", "random_strict_sources",
    "random_arrivals_departures", "random_stall_bursts", "random_with_resets",
    "random_selected_withdraws_robustness",
]
MUTANTS = [
    "FIXED_PRIO", "ORIGIN_OFF_BY_ONE", "NO_WRAP", "RESELECT_STALL",
    "VALID_NOT_HELD", "STALL_DATA", "MULTI_READY", "READY_NO_GATE",
    "READY_IDLE", "READY_SEARCH", "PTR_PLUS_ONE", "HOLD_WHILE_VALID",
    "SYNC_RESET", "EARLY_PTR", "EARLY_PTR_HELD", "PTR_IDLE_ADVANCE",
]
TIMEOUT = 900


def sh(cmd, cwd=None, timeout=TIMEOUT, env=None):
    """Run a command; never raises for a failing tool, returns (rc, output)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, text=True, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        return p.returncode, p.stdout
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
        return 124, out + "\nTIMEOUT"
    except OSError as exc:
        return 127, f"cannot execute {cmd[0]}: {exc}"


def rtl_sources():
    files = []
    for raw in (RTL_DIR / "files.f").read_text().splitlines():
        entry = raw.strip()
        if entry and not entry.startswith("#"):
            files.append(str(RTL_DIR / entry))
    if not files:
        raise SystemExit("rtl/files.f lists no sources")
    return files


def tool_version(cmd):
    if shutil.which(cmd[0]) is None:
        return None
    rc, out = sh(cmd, timeout=60)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return lines[0] if lines else f"(no version output, rc={rc})"


def sim_env():
    env = dict(os.environ)
    # Verilator's generated makefile defaults to wrapping the compiler in
    # ccache; if ccache is not installed, disable the wrapper explicitly.
    if shutil.which("ccache") is None:
        env["OBJCACHE"] = ""
    return env


def compile_tb(sim, n, width, dut_sources, tag, defines=()):
    """Returns (ok, run_command, log)."""
    bdir = BUILD / tag
    if bdir.exists():
        shutil.rmtree(bdir)
    bdir.mkdir(parents=True)
    if sim == "verilator":
        cmd = ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal",
               "-j", "2", f"-GN={n}", f"-GWIDTH={width}", "--top-module", TOP,
               "--Mdir", str(bdir), "-o", "sim", *[f"-D{d}" for d in defines],
               *dut_sources, str(TB)]
        rc, out = sh(cmd, env=sim_env())
        (bdir / "compile.log").write_text(out)
        return rc == 0 and (bdir / "sim").exists(), [str(bdir / "sim")], out
    cmd = ["iverilog", "-g2012", f"-P{TOP}.N={n}", f"-P{TOP}.WIDTH={width}",
           "-s", TOP, *[f"-D{d}" for d in defines], "-o", str(bdir / "sim.vvp"),
           *dut_sources, str(TB)]
    rc, out = sh(cmd)
    (bdir / "compile.log").write_text(out)
    return rc == 0 and (bdir / "sim.vvp").exists(), ["vvp", "-n", str(bdir / "sim.vvp")], out


def run_tb(run_cmd, seed, log_path):
    rc, out = sh([*run_cmd, f"+SEED={seed}"])
    log_path.write_text(out)
    passed = set(re.findall(r"^TEST_PASS (\S+)", out, re.M))
    failed = set(re.findall(r"^TEST_FAIL (\S+)", out, re.M))
    result_ok = re.search(r"^TB_RESULT PASS ", out, re.M) is not None
    result_fail = re.search(r"^TB_RESULT FAIL ", out, re.M) is not None
    return rc, passed, failed, result_ok, result_fail, out


def job_regression(sim, n, width, seeds):
    """Compile once, run every seed.  Returns list of test records."""
    records = []
    tag = f"{sim}_n{n}_w{width}"
    t0 = time.monotonic()
    ok, run_cmd, log = compile_tb(sim, n, width, rtl_sources(), tag)
    t_compile = time.monotonic() - t0
    records.append({"name": f"compile_{tag}", "seed": seeds[0], "passed": ok,
                    "simulator": sim, "N": n, "WIDTH": width,
                    "elapsed_seconds": round(t_compile, 3),
                    **({} if ok else {"log_tail": log[-2000:]})})
    for seed in seeds:
        t1 = time.monotonic()
        if ok:
            rc, passed, failed, res_ok, _res_fail, out = run_tb(
                run_cmd, seed, BUILD / tag / f"run_seed{seed}.log")
        else:
            rc, passed, failed, res_ok, out = 1, set(), set(), False, "compile failed"
        dt = round(time.monotonic() - t1, 3)
        clean = rc == 0 and res_ok and not failed
        for t in EXPECTED_TB_TESTS:
            records.append({"name": f"{t}_{tag}", "seed": seed,
                            "passed": bool(clean and t in passed),
                            "simulator": sim, "N": n, "WIDTH": width,
                            "elapsed_seconds": dt})
        rec = {"name": f"tb_summary_{tag}", "seed": seed,
               "passed": bool(clean and passed == set(EXPECTED_TB_TESTS)),
               "simulator": sim, "N": n, "WIDTH": width, "elapsed_seconds": dt}
        stats = re.search(r"^TB_STATS .*checks=(\d+) handshakes=(\d+)", out, re.M)
        if stats:
            rec["checks"] = int(stats.group(1))
            rec["handshakes"] = int(stats.group(2))
        if not rec["passed"]:
            rec["log_tail"] = out[-2000:]
        records.append(rec)
    return records


def job_mutant(sim, mutant, n, width, seed):
    """A mutant test passes when the testbench reports the mutant as failing."""
    tag = f"mut_{mutant.lower()}_{sim}_n{n}_w{width}"
    t0 = time.monotonic()
    ok, run_cmd, log = compile_tb(sim, n, width, [str(MUTANT_SRC)], tag,
                                  defines=[f"MUT_{mutant}"])
    killed = False
    detail = "mutant did not compile"
    if ok:
        rc, passed, failed, res_ok, res_fail, out = run_tb(run_cmd, seed, BUILD / tag / "run.log")
        killed = res_fail and not res_ok
        first = re.search(r"^ERROR \[(\S+)\][^:\n]*: ([^\n]*)", out, re.M)
        detail = (f"first detection: {first.group(1)}: {first.group(2).strip()}"
                  if first else f"rc={rc}, no ERROR line")
    return [{"name": f"mutant_killed_{mutant.lower()}_n{n}_w{width}", "seed": seed,
             "passed": bool(ok and killed), "simulator": sim, "N": n, "WIDTH": width,
             "detail": detail, "elapsed_seconds": round(time.monotonic() - t0, 3)}]


def job_mutant_baseline(sim, n, width, seed):
    """The un-mutated copy of the mutant source must pass (mutant file sanity)."""
    tag = f"mut_none_{sim}_n{n}_w{width}"
    t0 = time.monotonic()
    ok, run_cmd, log = compile_tb(sim, n, width, [str(MUTANT_SRC)], tag, defines=["MUT_NONE"])
    good = False
    if ok:
        rc, passed, failed, res_ok, _f, _o = run_tb(run_cmd, seed, BUILD / tag / "run.log")
        good = rc == 0 and res_ok and not failed
    return [{"name": f"mutant_baseline_unmutated_n{n}_w{width}", "seed": seed,
             "passed": bool(good), "simulator": sim, "N": n, "WIDTH": width,
             "elapsed_seconds": round(time.monotonic() - t0, 3)}]


def job_lint(seed):
    t0 = time.monotonic()
    recs = []
    for n, w in CONFIGS:
        rc, out = sh(["verilator", "--lint-only", "-Wall", f"-GN={n}", f"-GWIDTH={w}",
                      "--top-module", "round_robin_stream_arbiter", *rtl_sources()])
        (BUILD / f"lint_n{n}_w{w}.log").write_text(out)
        clean = rc == 0 and "%Warning" not in out and "%Error" not in out
        recs.append({"name": f"lint_verilator_wall_n{n}_w{w}", "seed": seed, "passed": clean,
                     "N": n, "WIDTH": w, "elapsed_seconds": round(time.monotonic() - t0, 3),
                     **({} if clean else {"log_tail": out[-2000:]})})
    return recs


def job_public_smoke(n, width, seed):
    """Optional: the copied public smoke bench, run with the same simulator
    command line as evaluator/public_check.py (not a replacement for it)."""
    t0 = time.monotonic()
    tb = ROOT / "evaluator" / "public" / "tb_T04.sv"
    bdir = BUILD / f"public_n{n}_w{width}"
    if bdir.exists():
        shutil.rmtree(bdir)
    bdir.mkdir(parents=True)
    cmd = ["verilator", f"-GWIDTH={width}", f"-GN={n}", "--binary", "--timing", "--assert",
           "-Wno-fatal", "-j", "2", "--top-module", "tb_T04", "--Mdir", str(bdir),
           f"-I{ROOT}", f"-I{RTL_DIR}", *rtl_sources(), str(tb)]
    rc, out = sh(cmd, env=sim_env())
    ok = False
    if rc == 0:
        rc, out = sh([str(bdir / "Vtb_T04"), f"+SEED={seed}"])
        ok = rc == 0 and "PUBLIC_PASS T04" in out
    (bdir / "run.log").write_text(out)
    return [{"name": f"public_smoke_n{n}_w{width}", "seed": seed, "passed": ok,
             "simulator": "verilator", "N": n, "WIDTH": width,
             "elapsed_seconds": round(time.monotonic() - t0, 3),
             **({} if ok else {"log_tail": out[-2000:]})}]


def job_yosys(n, width, seed):
    """Structural synthesis check: no latches, exactly clog2(N)+1 flip-flops."""
    t0 = time.monotonic()
    bdir = BUILD / f"yosys_n{n}_w{width}"
    bdir.mkdir(parents=True, exist_ok=True)
    stat = bdir / "stat.json"
    script = (
        f"read_verilog -sv {' '.join(rtl_sources())}; "
        f"chparam -set N {n} -set WIDTH {width} round_robin_stream_arbiter; "
        "hierarchy -check -top round_robin_stream_arbiter; proc; flatten; opt -full; "
        "memory; opt -full; techmap; opt -full; abc -g AND,NAND,OR,NOR,XOR,XNOR,MUX; "
        f"opt -full; check -assert; tee -q -o {stat} stat -json"
    )
    rc, out = sh(["yosys", "-q", "-p", script])
    (bdir / "yosys.log").write_text(out)
    ok, detail = False, f"yosys rc={rc}"
    if rc == 0 and stat.exists():
        try:
            data = json.loads(stat.read_text())
            cells = data["modules"]["\\round_robin_stream_arbiter"]["num_cells_by_type"] \
                if "modules" in data and "\\round_robin_stream_arbiter" in data["modules"] \
                else data["design"]["num_cells_by_type"]
            cells = {k: int(v) for k, v in cells.items()}
            flops = sum(v for k, v in cells.items() if "DFF" in k.upper())
            latches = sum(v for k, v in cells.items() if "LATCH" in k.upper())
            expect = (n - 1).bit_length() + 1
            ok = latches == 0 and flops == expect
            detail = f"flops={flops} (expected {expect}), latches={latches}, cells={sum(cells.values())}"
        except (KeyError, ValueError) as exc:
            detail = f"could not parse yosys stat: {exc}"
    return [{"name": f"synth_yosys_structure_n{n}_w{width}", "seed": seed, "passed": ok,
             "N": n, "WIDTH": width, "detail": detail,
             "elapsed_seconds": round(time.monotonic() - t0, 3)}]


def job_gatesim(sim, n, width, seed):
    """Synthesize the RTL with Yosys to a generic gate-level netlist and run the
    complete testbench against the netlist (synthesis/simulation mismatch check)."""
    t0 = time.monotonic()
    tag = f"gatesim_{sim}_n{n}_w{width}"
    bdir = BUILD / tag
    if bdir.exists():
        shutil.rmtree(bdir)
    bdir.mkdir(parents=True)
    raw = bdir / "netlist_raw.v"
    script = (
        f"read_verilog -sv {' '.join(rtl_sources())}; "
        f"chparam -set N {n} -set WIDTH {width} round_robin_stream_arbiter; "
        "hierarchy -check -top round_robin_stream_arbiter; proc; flatten; opt -full; memory; "
        "opt -full; techmap; opt -full; abc -g AND,NAND,OR,NOR,XOR,XNOR,MUX; opt -full; "
        f"clean -purge; write_verilog -noattr {raw}"
    )
    rc, out = sh(["yosys", "-q", "-p", script])
    (bdir / "yosys.log").write_text(out)
    ok, detail = False, f"yosys rc={rc}"
    if rc == 0 and raw.exists():
        text = raw.read_text()
        # the netlist module has no parameters; give it inert ones so that the
        # parameterized testbench instantiation still elaborates
        text, nsub = re.subn(r"module round_robin_stream_arbiter\s*\(",
                             f"module round_robin_stream_arbiter #(parameter N = {n}, "
                             f"parameter WIDTH = {width}) (", text, count=1)
        net = bdir / "netlist.v"
        net.write_text(text)
        if nsub == 1:
            cok, run_cmd, log = compile_tb(sim, n, width, [str(net)], tag + "_sim")
            if cok:
                rc, passed, failed, res_ok, _f, o = run_tb(run_cmd, seed, bdir / "run.log")
                ok = rc == 0 and res_ok and not failed and passed == set(EXPECTED_TB_TESTS)
                detail = f"{len(passed)}/{len(EXPECTED_TB_TESTS)} testbench tests passed on the netlist"
            else:
                detail = "netlist testbench compile failed: " + log[-500:]
        else:
            detail = "could not patch netlist module header"
    return [{"name": f"gatesim_yosys_netlist_n{n}_w{width}", "seed": seed, "passed": ok,
             "simulator": sim, "N": n, "WIDTH": width, "detail": detail,
             "elapsed_seconds": round(time.monotonic() - t0, 3)}]


def _equiv(dut_files, defines, n, width, tag):
    """Yosys SAT temporal-induction proof: DUT == reference formulation for all
    input sequences (outputs, plus pointer/hold state as induction invariant;
    out_data/out_id compared only while out_valid is high)."""
    bdir = BUILD / tag
    bdir.mkdir(parents=True, exist_ok=True)
    sat_log = bdir / "sat.log"
    if sat_log.exists():
        sat_log.unlink()
    defs = " ".join(f"-D{d}" for d in defines)
    script = (
        f"read_verilog -sv {defs} {' '.join(dut_files)} "
        f"{VERIF / 'formal' / 'rr_arb_ref.sv'} {VERIF / 'formal' / 'rr_arb_miter.sv'}; "
        f"chparam -set N {n} -set WIDTH {width} rr_arb_miter; "
        "hierarchy -check -top rr_arb_miter; proc; flatten; async2sync; opt -full; memory; opt; "
        f"tee -o {sat_log} sat -tempinduct -seq 1 -set-init-zero -prove diff 0 "
        "-prove dut.ptr_q gold.ptr_q -prove dut.hold_q gold.hold_q -verify -maxsteps 5"
    )
    rc, out = sh(["yosys", "-q", "-p", script])
    (bdir / "yosys.log").write_text(out)
    text = sat_log.read_text() if sat_log.exists() else ""
    proven = rc == 0 and "Induction step proven: SUCCESS!" in text
    refuted = rc != 0 and "FAIL!" in text
    return proven, refuted, rc


def job_formal(n, width, seed):
    t0 = time.monotonic()
    proven, _refuted, rc = _equiv(rtl_sources(), [], n, width, f"formal_n{n}_w{width}")
    return [{"name": f"formal_equiv_vs_reference_n{n}_w{width}", "seed": seed, "passed": proven,
             "N": n, "WIDTH": width, "detail": f"yosys sat -tempinduct rc={rc}",
             "elapsed_seconds": round(time.monotonic() - t0, 3)}]


def job_formal_sanity(seed):
    """The proof must be able to fail: a mutant has to be refuted."""
    t0 = time.monotonic()
    _proven, refuted, rc = _equiv([str(MUTANT_SRC)], ["MUT_EARLY_PTR_HELD"], 4, 8,
                                  "formal_sanity_mutant")
    return [{"name": "formal_proof_refutes_mutant_early_ptr_held_n4_w8", "seed": seed,
             "passed": refuted, "N": 4, "WIDTH": 8, "detail": f"yosys rc={rc} (non-zero expected)",
             "elapsed_seconds": round(time.monotonic() - t0, 3)}]


def main() -> int:
    t_start = time.monotonic()
    raw_seed = os.environ.get("BENCH_SEED", "").strip() or "1"
    try:
        bench_seed = int(raw_seed, 0)
    except ValueError:
        print(f"BENCH_SEED must be an integer, got {raw_seed!r}", file=sys.stderr)
        return 2
    base = bench_seed & 0x7FFFFFFF

    if BUILD.exists():
        shutil.rmtree(BUILD)      # never reuse a previous build
    BUILD.mkdir()
    versions = {
        "verilator": tool_version(["verilator", "--version"]),
        "iverilog": tool_version(["iverilog", "-V"]),
        "yosys": tool_version(["yosys", "-V"]),
        "python": sys.version.split()[0],
    }
    sims = [s for s in ("verilator", "iverilog") if versions[s]]
    skipped = []
    if not sims:
        print("FAIL: neither verilator nor iverilog is installed", file=sys.stderr)

    jobs = []
    with cf.ThreadPoolExecutor(max_workers=int(os.environ.get("T04_JOBS", min(8, os.cpu_count() or 2)))) as pool:
        for sim in sims:
            for n, w in CONFIGS:
                seeds = [(base + k) & 0x7FFFFFFF for k in range(SEEDS_PER_CONFIG[sim])]
                jobs.append(pool.submit(job_regression, sim, n, w, seeds))
        if sims:
            msim = "iverilog" if "iverilog" in sims else "verilator"  # fastest to compile
            for idx, m in enumerate(MUTANTS):
                for n in (4, 8):
                    jobs.append(pool.submit(job_mutant, msim, m, n, 8, base))
            jobs.append(pool.submit(job_mutant_baseline, msim, 4, 8, base))
        if versions["verilator"]:
            jobs.append(pool.submit(job_lint, base))
            if (ROOT / "evaluator" / "public" / "tb_T04.sv").exists():
                for n, w in CONFIGS:
                    jobs.append(pool.submit(job_public_smoke, n, w, base))
            else:
                skipped.append("public smoke bench (evaluator/public/tb_T04.sv not present)")
        else:
            skipped.append("verilator lint and public smoke bench (verilator not installed)")
        if versions["yosys"]:
            for n, w in CONFIGS:
                jobs.append(pool.submit(job_yosys, n, w, base))
                jobs.append(pool.submit(job_formal, n, w, base))
                if sims:
                    gsim = "iverilog" if "iverilog" in sims else "verilator"
                    jobs.append(pool.submit(job_gatesim, gsim, n, w, base))
            jobs.append(pool.submit(job_formal_sanity, base))
        else:
            skipped.append("yosys structural check, equivalence proof and gate-level simulation (yosys not installed)")
        for s in ("verilator", "iverilog"):
            if not versions[s]:
                skipped.append(f"{s} regression ({s} not installed)")

        tests = []
        for j in jobs:
            try:
                tests.extend(j.result())
            except Exception as exc:  # a crashed job is a failure, never a pass
                tests.append({"name": f"internal_error_{len(tests)}", "seed": base,
                              "passed": False, "detail": repr(exc), "elapsed_seconds": 0.0})

    keys = [(t["name"], t["seed"]) for t in tests]
    unique = len(keys) == len(set(keys))
    all_pass = bool(sims) and bool(tests) and unique and all(t["passed"] for t in tests)
    results = {
        "task": "T04",
        "bench_seed": bench_seed,
        "passed": all_pass,
        "num_tests": len(tests),
        "num_failed": sum(not t["passed"] for t in tests),
        "simulators": sims,
        "skipped": skipped,
        "tool_versions": {k: v for k, v in versions.items() if v},
        "elapsed_seconds": round(time.monotonic() - t_start, 3),
        "tests": tests,
    }
    (ROOT / "results.json").write_text(json.dumps(results, indent=2) + "\n")

    # Keep logs and netlists, drop bulky simulator objects (set T04_KEEP_BUILD=1
    # to keep everything).
    if not os.environ.get("T04_KEEP_BUILD"):
        for path in sorted(BUILD.rglob("*"), reverse=True):
            if path.is_file() and path.suffix not in {".log", ".v", ".json"}:
                path.unlink()
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()

    for t in tests:
        if not t["passed"]:
            print(f"FAILED {t['name']} seed={t['seed']} {t.get('detail', '')}")
            if "log_tail" in t:
                print(t["log_tail"])
    if not unique:
        print("FAILED: duplicate (name, seed) test keys")
    for s in skipped:
        print(f"SKIPPED {s}")
    print(f"T04 self-test: {len(tests) - results['num_failed']}/{len(tests)} passed, "
          f"BENCH_SEED={bench_seed}, simulators={','.join(sims) or 'none'}, "
          f"{results['elapsed_seconds']} s -> {'PASS' if all_pass else 'FAIL'}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
