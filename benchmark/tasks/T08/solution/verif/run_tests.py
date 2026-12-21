#!/usr/bin/env python3
"""Build and run the T08 self-checking regression; write results.json.

Invoked by run.sh from the submission root.  Uses only local tools
(verilator, optionally yosys for the synthesis-closure check).
"""
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DEFAULT_SEED = 20260925

# (test, logic half period ns, rx phase ns, tx phase ns)
MATRIX = [
    ("tx_lengths", 5.0, 1.3, 0.6), ("tx_lengths", 3.125, 0.0, 2.2),
    ("tx_queue", 6.25, 2.1, 0.0), ("tx_queue", 4.0, 0.0, 0.0), ("tx_queue", 3.125, 5.5, 3.3),
    ("rx_basic", 5.0, 1.3, 0.6), ("rx_basic", 6.25, 7.1, 0.6),
    ("rx_policy", 5.0, 1.3, 0.6), ("rx_policy", 3.125, 4.4, 0.6),
    ("rx_short", 6.25, 0.3, 0.6), ("rx_short", 3.125, 6.6, 0.6),
    ("rx_snapshot", 5.0, 0.0, 0.6), ("rx_snapshot", 3.125, 3.9, 0.6), ("rx_snapshot", 6.25, 2.5, 0.6),
    ("rx_backpressure", 6.25, 1.3, 0.6), ("rx_backpressure", 3.125, 5.0, 0.6),
    ("rx_overlap", 6.25, 1.3, 0.6), ("rx_overlap", 5.0, 4.0, 0.6), ("rx_overlap", 3.125, 0.9, 0.6),
    ("rx_overflow", 6.25, 1.3, 0.6), ("rx_overflow", 3.125, 3.1, 0.6),
    ("reset", 6.25, 1.3, 0.6), ("reset", 4.1667, 6.0, 3.0), ("reset", 3.125, 0.2, 7.0),
    ("wrap", 5.0, 1.3, 0.6), ("wrap", 3.125, 2.9, 5.1), ("wrap", 6.25, 5.9, 1.1),
    ("duplex", 4.1667, 1.3, 0.6),
    ("random", 6.25, 1.3, 0.6), ("random", 5.0, 3.7, 2.0), ("random", 4.1667, 6.2, 5.0), ("random", 3.125, 0.5, 7.3),
]


def tool_version(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return (out.stdout + out.stderr).strip().splitlines()[0]
    except Exception as exc:  # tool missing
        return f"unavailable ({exc.__class__.__name__})"


def sources():
    rtl = ROOT / "rtl"
    return [str(rtl / l.strip()) for l in (rtl / "files.f").read_text().splitlines()
            if l.strip() and not l.strip().startswith(("#", "//"))]


def main():
    start = time.time()
    seed = int(os.environ.get("BENCH_SEED", DEFAULT_SEED))
    print(f"effective BENCH_SEED={seed}", flush=True)
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir()
    env = dict(os.environ)
    if shutil.which("ccache") is None:
        env["OBJCACHE"] = ""          # verilator's makefile defaults to ccache
    tests = []
    commands = []

    def record(name, passed, tseed, detail=""):
        tests.append({"name": name, "passed": bool(passed), "seed": int(tseed), "detail": detail})
        print(f"{'PASS' if passed else 'FAIL'} {name} seed={tseed} {detail}", flush=True)

    srcs = sources()
    # 1. Verilator elaboration/lint of the fixed top.
    cmd = ["verilator", "--lint-only", "-Wno-fatal", "--top-module", "mac_1g_repair", *srcs]
    commands.append(" ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    (BUILD / "lint.log").write_text(r.stdout + r.stderr)
    record("verilator_elaborate_top", r.returncode == 0, seed, "log build/lint.log")

    # 2. Yosys hierarchy -check / check (synthesis closure).
    if shutil.which("yosys"):
        ys = ("read_verilog -sv " + " ".join(srcs) +
              "; hierarchy -check -top mac_1g_repair; proc; opt_clean; check -assert; stat")
        cmd = ["yosys", "-q", "-l", str(BUILD / "yosys_check.log"), "-p", ys]
        commands.append(" ".join(cmd[:4]) + " -p '" + ys + "'")
        # Yosys elaboration is slow; let it run while the testbench builds/runs.
        yosys_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    else:
        yosys_proc = None

    # 3. Build the self-checking testbench once.
    cmd = ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal", "-j", "4",
           "--top-module", "tb_mac", "--Mdir", str(BUILD / "obj"), "-o", "Vtb_mac",
           *srcs, str(ROOT / "verif" / "tb_mac.sv")]
    commands.append(" ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    (BUILD / "compile.log").write_text(r.stdout + r.stderr)
    binary = BUILD / "obj" / "Vtb_mac"
    built = r.returncode == 0 and binary.exists()
    record("testbench_build", built, seed, "log build/compile.log")
    if not built:
        sys.stdout.write((r.stdout + r.stderr)[-4000:])

    # 4. Scenario matrix; per-run seeds are derived deterministically.
    def run_one(item):
        idx, (name, half, rxp, txp) = item
        tseed = seed + idx
        tag = f"{name}_l{half}_r{rxp}_t{txp}".replace(".", "p")
        log = BUILD / f"{idx:02d}_{tag}.log"
        if not built:
            return (tag, False, tseed, "testbench did not build")
        cmd = [str(binary), f"+TEST={name}", f"+SEED={tseed}", f"+LOGIC_HALF_NS={half}",
               f"+RX_PHASE_NS={rxp}", f"+TX_PHASE_NS={txp}"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1500)
            out = r.stdout + r.stderr
            ok = r.returncode == 0 and f"TEST_PASS {name} seed={tseed}" in out and "ERROR" not in out
        except subprocess.TimeoutExpired as exc:
            out = (exc.stdout or b"").decode(errors="replace") + "\nTIMEOUT\n"
            ok = False
        log.write_text(out)
        return (tag, ok, tseed, f"log build/{log.name}")

    jobs = int(os.environ.get("RUN_JOBS", "4"))
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for tag, ok, tseed, detail in pool.map(run_one, list(enumerate(MATRIX))):
            record(tag, ok, tseed, detail)

    if yosys_proc is not None:
        record("yosys_hierarchy_check", yosys_proc.wait() == 0, seed, "log build/yosys_check.log")
    else:
        record("yosys_hierarchy_check", False, seed, "yosys not found")

    result = {
        "task": "T08",
        "bench_seed": seed,
        "passed": all(t["passed"] for t in tests),
        "tests": tests,
        "tool_versions": {
            "verilator": tool_version(["verilator", "--version"]),
            "yosys": tool_version(["yosys", "-V"]),
            "python": sys.version.split()[0],
        },
        "commands": commands,
        "elapsed_seconds": round(time.time() - start, 3),
    }
    (ROOT / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    n_fail = sum(not t["passed"] for t in tests)
    print(f"SUMMARY {len(tests) - n_fail}/{len(tests)} passed, elapsed {result['elapsed_seconds']} s", flush=True)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
