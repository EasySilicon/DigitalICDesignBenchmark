#!/usr/bin/env python3
"""Regression driver for the T05 asynchronous FIFO.  Invoked by ../run.sh.

Builds everything from scratch under build/run, runs every test, and writes
results.json in the workspace root.  Exit status is 0 only if every test passed.

Environment:
  BENCH_SEED   integer master seed (default 12345); every test seed is derived
               deterministically from it and the test name.
  BENCH_JOBS   parallel jobs (default: min(16, cpu count))
  BENCH_NTX    read transactions per random test (default 100000)
  BENCH_SKIP_YOSYS  if set, behave as if Yosys were not installed (the Yosys
               based checks are then listed under "skipped", never as passed)
"""
import concurrent.futures as cf
import json
import os
import shutil
import subprocess
import sys
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RTL = os.path.join(ROOT, "rtl")
VERIF = os.path.join(ROOT, "verif")
BUILD = os.path.join(ROOT, "build", "run")
TB = os.path.join(VERIF, "tb_async_fifo.sv")

CONFIGS = [(8, 8), (32, 8), (8, 16), (32, 16)]
SIM_TESTS = ["directed", "rand_2to3", "rand_3to2", "rand_3to5", "rand_5to3",
             "rand_near1", "rand_fastwr", "rand_fastrd", "rand_dynamic",
             "reset_stress"]
GLS_TESTS = ["directed", "reset_stress", "rand_near1"]
ICARUS_TESTS = [((8, 8), "directed"), ((8, 8), "rand_near1"),
                ((32, 16), "directed"), ((32, 16), "reset_stress")]

# name, [(old, new), ...], description
MUTANTS = [
    ("missing_sync_stage_rd",
     [("(rd_gray_nxt != wr_gray_rsync2)", "(rd_gray_nxt != wr_gray_rsync1)")],
     "read side uses the first synchroniser stage"),
    ("missing_sync_stage_wr",
     [("rd_gray_wsync2[PW-1:PW-2]", "rd_gray_wsync1[PW-1:PW-2]"),
      ("rd_gray_wsync2[PW-3:0]});", "rd_gray_wsync1[PW-3:0]});")],
     "write side uses the first synchroniser stage"),
    ("unsynchronised_valid",
     [("(rd_gray_nxt != wr_gray_rsync2)", "(rd_gray_nxt != wr_gray)")],
     "write pointer used in the read domain without synchroniser"),
    ("binary_pointer_crossing",
     [("gray_inc(wr_gray)", "(wr_gray + 1'b1)"),
      ("gray_inc(rd_gray)", "(rd_gray + 1'b1)"),
      ("{~rd_gray_wsync2[PW-1:PW-2],", "{~rd_gray_wsync2[PW-1], rd_gray_wsync2[PW-2],"),
      ("{wr_gray[PW-1] ^ wr_gray[PW-2], wr_gray[PW-3:0]}", "wr_gray[AW-1:0]"),
      ("{rd_gray[PW-1] ^ rd_gray[PW-2], rd_gray[PW-3:0]}", "rd_gray[AW-1:0]")],
     "functionally correct FIFO whose pointers cross in binary"),
    ("full_compare_msb_only",
     [("{~rd_gray_wsync2[PW-1:PW-2],", "{~rd_gray_wsync2[PW-1], rd_gray_wsync2[PW-2],")],
     "incorrect full comparison"),
    ("full_from_current_pointer",
     [("(wr_gray_nxt == {~rd_gray_wsync2", "(wr_gray == {~rd_gray_wsync2")],
     "full flag one write late"),
    ("valid_from_current_pointer",
     [("(rd_gray_nxt != wr_gray_rsync2)", "(rd_gray != wr_gray_rsync2)")],
     "valid flag one read late (empty read)"),
    ("write_when_full",
     [("wire          wr_fire     = wr_valid & ~full_q;", "wire          wr_fire     = wr_valid;")],
     "write accepted while full"),
    ("read_when_empty",
     [("wire          rd_fire     = rd_ready & valid_q;", "wire          rd_fire     = rd_ready;")],
     "read pointer advances while empty"),
    ("reset_residue_rd_ptr",
     [("      rd_gray        <= {PW{1'b0}};\n", "")],
     "read pointer not cleared by rd_rst_n"),
    ("reset_residue_wr_ptr",
     [("      wr_gray        <= {PW{1'b0}};\n", "")],
     "write pointer not cleared by wr_rst_n"),
    ("reset_residue_sync",
     [("      wr_gray_rsync1 <= {PW{1'b0}};\n      wr_gray_rsync2 <= {PW{1'b0}};\n", "")],
     "read-domain synchroniser chain not cleared by rd_rst_n"),
    ("reset_residue_valid_flag",
     [("      valid_q        <= 1'b0;\n", "")],
     "valid flag not cleared by rd_rst_n"),
    ("reset_residue_full_flag",
     [("      full_q         <= 1'b0;\n", "")],
     "full flag not cleared by wr_rst_n"),
]


def seed_for(master, name):
    return (master * 1000003 + zlib.crc32(name.encode())) & 0x7FFFFFFF


def sh(cmd, log, timeout, env=None, cwd=None):
    """Run a command, write its transcript to `log`, return (rc, output)."""
    try:
        res = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout,
                             env=env, cwd=cwd)
        rc, out = res.returncode, res.stdout + res.stderr
    except subprocess.TimeoutExpired as exc:
        rc, out = 124, "TIMEOUT after %ss\n%s" % (timeout, exc.stdout or "")
    except OSError as exc:
        rc, out = 127, "cannot execute %s: %s" % (cmd[0], exc)
    with open(log, "w") as fh:
        fh.write("$ " + " ".join(cmd) + "\n" + out + "\n[exit %d]\n" % rc)
    return rc, out


def tool_version(cmd):
    try:
        res = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        text = (res.stdout + res.stderr).strip().splitlines()
        return text[0].strip() if text else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


def rtl_sources(rtl_dir):
    out = []
    with open(os.path.join(rtl_dir, "files.f")) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(os.path.join(rtl_dir, line))
    return out


def build_verilator(tag, rtl_dir, width, depth, env):
    mdir = os.path.join(BUILD, "obj_" + tag)
    cmd = ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal",
           "-Wno-ZERODLY", "-Wno-WIDTH", "-j", "2",
           "-GWIDTH=%d" % width, "-GDEPTH=%d" % depth,
           "--top-module", "tb_async_fifo", "--Mdir", mdir,
           *rtl_sources(rtl_dir), TB]
    rc, out = sh(cmd, os.path.join(BUILD, "logs", "build_%s.log" % tag), 900, env=env)
    if os.path.isdir(mdir):          # precompiled headers are ~150 MB per build
        for f in os.listdir(mdir):
            if f.endswith(".gch"):
                os.remove(os.path.join(mdir, f))
    return rc == 0, os.path.join(mdir, "Vtb_async_fifo"), out[-1500:]


def run_sim(binary_cmd, test, seed, ntx, log):
    t0 = time.monotonic()
    rc, out = sh(binary_cmd + ["+TEST=" + test, "+SEED=%d" % seed, "+NTX=%d" % ntx],
                 log, 1800)
    passed = (rc == 0) and ("TB_PASS test=" + test in out) and ("TB_FAIL" not in out)
    line = ""
    for ln in out.splitlines():
        if ln.startswith("TB_PASS") or ln.startswith("TB_FAIL"):
            line = ln
            break
    if not line:
        line = "no TB_PASS/TB_FAIL line (exit %d)" % rc
    return passed, line, time.monotonic() - t0


def main():
    t_start = time.monotonic()
    master = int(os.environ.get("BENCH_SEED", "12345"), 0)
    jobs = int(os.environ.get("BENCH_JOBS", str(min(16, os.cpu_count() or 4))))
    ntx = int(os.environ.get("BENCH_NTX", "100000"))

    if os.path.isdir(BUILD):
        shutil.rmtree(BUILD)
    os.makedirs(os.path.join(BUILD, "logs"))
    logs = os.path.join(BUILD, "logs")

    env = dict(os.environ)
    # This Verilator install defaults to wrapping the compiler in ccache; when
    # ccache is not installed the generated makefile would fail, so disable it.
    if shutil.which("ccache") is None:
        env["OBJCACHE"] = ""

    tools = {
        "verilator": tool_version(["verilator", "--version"]),
        "yosys": tool_version(["yosys", "-V"]),
        "iverilog": tool_version(["iverilog", "-V"]),
        "python": sys.version.split()[0],
    }
    have_icarus = shutil.which("iverilog") is not None and shutil.which("vvp") is not None
    # Yosys-based checks are skipped (and reported as skipped, never as passed)
    # when Yosys is not installed; BENCH_SKIP_YOSYS=1 forces that path.
    have_yosys = shutil.which("yosys") is not None and not os.environ.get("BENCH_SKIP_YOSYS")
    skipped = []
    if not have_icarus:
        skipped.append("sim_icarus.* and gls_icarus.* (iverilog/vvp not found)")
    if not have_yosys:
        skipped.append("netlist_cdc.*, synth.*, gls_icarus.* and the structural part of "
                       "mutant_detected.* (yosys not found or BENCH_SKIP_YOSYS set)")

    tests = []          # result records

    def record(name, passed, elapsed, detail, seed=None):
        tests.append({"name": name, "seed": seed_for(master, name) if seed is None else seed,
                      "passed": bool(passed), "elapsed_seconds": round(elapsed, 3),
                      "detail": detail})

    pool = cf.ThreadPoolExecutor(max_workers=jobs)

    # ---------------- mutant sources ----------------
    base_text = open(os.path.join(RTL, "asynchronous_fifo.v")).read()
    mutant_dirs = {}
    mutant_gen_errors = {}
    for mname, subs, _ in MUTANTS:
        mdir = os.path.join(BUILD, "mutants", mname)
        os.makedirs(mdir)
        text = base_text
        for old, new in subs:
            if old not in text:
                mutant_gen_errors[mname] = "pattern not found in RTL: %r" % old
            text = text.replace(old, new)
        with open(os.path.join(mdir, "asynchronous_fifo.v"), "w") as fh:
            fh.write(text)
        with open(os.path.join(mdir, "files.f"), "w") as fh:
            fh.write("asynchronous_fifo.v\n")
        mutant_dirs[mname] = mdir

    # ---------------- builds (parallel) ----------------
    t_b = time.monotonic()
    builds = {}
    for w, d in CONFIGS:
        tag = "w%d_d%d" % (w, d)
        builds[tag] = pool.submit(build_verilator, tag, RTL, w, d, env)
    for mname in mutant_dirs:
        builds["mut_" + mname] = pool.submit(build_verilator, "mut_" + mname,
                                             mutant_dirs[mname], 8, 8, env)
    icarus_bins = {}
    if have_icarus:
        for (w, d) in sorted(set(c for c, _ in ICARUS_TESTS)):
            tag = "w%d_d%d" % (w, d)
            vvp = os.path.join(BUILD, "iv_%s.vvp" % tag)
            cmd = ["iverilog", "-g2012", "-Ptb_async_fifo.WIDTH=%d" % w,
                   "-Ptb_async_fifo.DEPTH=%d" % d, "-s", "tb_async_fifo", "-o", vvp,
                   *rtl_sources(RTL), TB]
            icarus_bins[tag] = (pool.submit(sh, cmd, os.path.join(logs, "build_iv_%s.log" % tag), 600), vvp)
    built = {k: f.result() for k, f in builds.items()}
    build_time = time.monotonic() - t_b

    # ---------------- main simulations ----------------
    futs = []
    for w, d in CONFIGS:
        tag = "w%d_d%d" % (w, d)
        ok, binary, tail = built[tag]
        record("build.verilator.%s" % tag, ok, build_time, "ok" if ok else tail)
        if not ok:
            for t in SIM_TESTS:
                record("sim.%s.%s" % (t, tag), False, 0.0, "testbench build failed")
            continue
        for t in SIM_TESTS:
            name = "sim.%s.%s" % (t, tag)
            futs.append((name, pool.submit(run_sim, [binary], t, seed_for(master, name), ntx,
                                           os.path.join(logs, name + ".log"))))
    if have_icarus:
        for (w, d), t in ICARUS_TESTS:
            tag = "w%d_d%d" % (w, d)
            name = "sim_icarus.%s.%s" % (t, tag)
            (rc, out), vvp = icarus_bins[tag][0].result(), icarus_bins[tag][1]
            if rc != 0:
                record(name, False, 0.0, "iverilog build failed: " + out[-500:])
                continue
            futs.append((name, pool.submit(run_sim, ["vvp", "-n", vvp], t,
                                           seed_for(master, name), ntx,
                                           os.path.join(logs, name + ".log"))))

    # ---------------- structural checks ----------------
    def netlist(rtl_dir, w, d, work):
        t0 = time.monotonic()
        rc, out = sh([sys.executable, os.path.join(VERIF, "netlist_check.py"), rtl_dir,
                      str(w), str(d), work], work + ".log", 600)
        lines = [ln for ln in out.splitlines() if ln.startswith("NETLIST_")]
        return rc == 0 and bool(lines) and lines[0].startswith("NETLIST_PASS"), \
            (lines[0] if lines else "no result (exit %d)" % rc), time.monotonic() - t0

    def synth(w, d, work):
        t0 = time.monotonic()
        rc, out = sh([sys.executable, os.path.join(VERIF, "synth_check.py"), RTL,
                      str(w), str(d), work], work + ".log", 900)
        lines = [ln for ln in out.splitlines() if ln.startswith("SYNTH_")]
        return rc == 0 and bool(lines) and lines[0].startswith("SYNTH_PASS"), \
            (lines[0] if lines else "no result (exit %d)" % rc), time.monotonic() - t0

    nl_futs, syn_futs = [], []
    for w, d in (CONFIGS if have_yosys else []):
        tag = "w%d_d%d" % (w, d)
        nl_futs.append(("netlist_cdc.%s" % tag,
                        pool.submit(netlist, RTL, w, d, os.path.join(BUILD, "netlist_" + tag))))
        syn_futs.append(("synth.%s" % tag,
                         pool.submit(synth, w, d, os.path.join(BUILD, "synth_" + tag))))

    # ---------------- gate-level simulation of the synthesised netlist ----------
    # 4-state (Icarus) simulation of the Yosys netlist: checks that synthesis
    # preserved behaviour and that the unreset storage never leaks X/stale data.
    def gls(w, d, tag, syn_future):
        out = []
        syn_ok = syn_future.result()[0]
        names = ["gls_icarus.%s.%s" % (t, tag) for t in GLS_TESTS]
        if not syn_ok:
            return [(n, False, "synthesis failed, no netlist", 0.0) for n in names]
        vvp = os.path.join(BUILD, "gls_%s.vvp" % tag)
        cmd = ["iverilog", "-g2012", "-DTB_GATE", "-DTB_NO_WHITEBOX",
               "-Ptb_async_fifo.WIDTH=%d" % w, "-Ptb_async_fifo.DEPTH=%d" % d,
               "-s", "tb_async_fifo", "-o", vvp,
               os.path.join(BUILD, "synth_" + tag, "netlist_generic.v"), TB]
        rc, o = sh(cmd, os.path.join(logs, "build_gls_%s.log" % tag), 600)
        if rc != 0:
            return [(n, False, "iverilog gate-level build failed: " + o[-300:], 0.0) for n in names]
        for t, n in zip(GLS_TESTS, names):
            p, detail, el = run_sim(["vvp", "-n", vvp], t, seed_for(master, n),
                                    min(ntx, 20000), os.path.join(logs, n + ".log"))
            out.append((n, p, detail, el))
        return out

    gls_futs = []
    if have_icarus and have_yosys:
        for (w, d), (_, sf) in zip(CONFIGS, syn_futs):
            gls_futs.append(pool.submit(gls, w, d, "w%d_d%d" % (w, d), sf))

    # ---------------- mutants: every one must be detected ----------------
    mut_futs = {}
    for mname, _, _ in MUTANTS:
        ok, binary, tail = built["mut_" + mname]
        entry = {"build": (ok, tail)}
        if have_yosys:
            entry["netlist"] = pool.submit(netlist, mutant_dirs[mname], 8, 8,
                                           os.path.join(BUILD, "netlist_mut_" + mname))
        if ok:
            for t in ("directed", "rand_2to3", "reset_stress"):
                nm = "mutant.%s.%s" % (mname, t)
                entry[t] = pool.submit(run_sim, [binary], t, seed_for(master, nm),
                                       min(ntx, 20000), os.path.join(logs, nm + ".log"))
        mut_futs[mname] = entry

    # ---------------- public smoke test (only if the evaluator copy exists) ----
    smoke_futs = []
    pub = os.path.join(ROOT, "evaluator", "public_check.py")
    if os.path.isfile(pub):
        def smoke(w, d, log):
            t0 = time.monotonic()
            rc, out = sh([sys.executable, pub, "T05", ROOT, "--width", str(w),
                          "--depth", str(d)], log, 600, env=env)
            return rc == 0 and '"passed": true' in out, \
                ("PUBLIC_PASS" if rc == 0 else out[-400:]), time.monotonic() - t0
        for w, d in CONFIGS:
            tag = "w%d_d%d" % (w, d)
            smoke_futs.append(("public_smoke.%s" % tag,
                               pool.submit(smoke, w, d, os.path.join(logs, "public_smoke_%s.log" % tag))))

    # ---------------- collect ----------------
    for name, f in futs + nl_futs + syn_futs + smoke_futs:
        passed, detail, el = f.result()
        record(name, passed, el, detail)
    for gf in gls_futs:
        for n, p, detail, el in gf.result():
            record(n, p, el, detail)
    for mname, _, desc in MUTANTS:
        entry = mut_futs[mname]
        name = "mutant_detected.%s" % mname
        if mname in mutant_gen_errors:
            record(name, False, 0.0, mutant_gen_errors[mname])
            continue
        detectors = []
        el = 0.0
        if "netlist" in entry:
            nl_pass, nl_detail, t = entry["netlist"].result()
            el += t
            if not nl_pass:
                detectors.append("netlist[%s]" % nl_detail[:110])
        if not entry["build"][0]:
            detectors.append("verilator-build-error")
        for t_name in ("directed", "rand_2to3", "reset_stress"):
            if t_name in entry:
                p, detail, t = entry[t_name].result()
                el += t
                if not p:
                    detectors.append("%s[%s]" % (t_name, detail.split(" : ")[-1][:90]))
        sim_detect = any(not x.startswith("netlist") for x in detectors)
        record(name, len(detectors) > 0, el,
               "%s -> %s" % (desc, "; ".join(detectors) if detectors else "NOT DETECTED")
               + ("" if sim_detect or not detectors else " (structural check only)"))
    pool.shutdown()

    all_pass = all(t["passed"] for t in tests) and len(tests) > 0
    result = {
        "task": "T05",
        "bench_seed": master,
        "transactions_per_random_test": ntx,
        "passed": all_pass,
        "num_tests": len(tests),
        "num_failed": sum(1 for t in tests if not t["passed"]),
        "tests": tests,
        "skipped": skipped,
        "tool_versions": tools,
        "elapsed_seconds": round(time.monotonic() - t_start, 3),
    }
    with open(os.path.join(ROOT, "results.json"), "w") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")
    for t in tests:
        print("%-4s %-46s seed=%-11d %7.2fs  %s" % ("PASS" if t["passed"] else "FAIL",
              t["name"], t["seed"], t["elapsed_seconds"], t["detail"][:200]))
    for sk in skipped:
        print("SKIP " + sk)
    print("\n%s: %d tests, %d failed, BENCH_SEED=%d, %.1fs  (results.json written)"
          % ("ALL PASS" if all_pass else "FAILED", len(tests), result["num_failed"],
             master, result["elapsed_seconds"]))
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
