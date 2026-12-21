#!/usr/bin/env python3
"""Build and run the self-checking regression; write results.json.

Deterministic for a given BENCH_SEED (default 1).  Exit status is nonzero if
the build or any test fails.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "verif"
DEFAULT_SEED = 1
# (test name, number of derived seeds)
TESTS = [("train", 1), ("payload", 1), ("gaps", 1), ("loss", 1), ("slip", 1),
         ("reset", 1), ("false", 1), ("random", 3)]


def tool_version(cmd):
    try:
        out = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        text = (out.stdout + out.stderr).strip().splitlines()
        return text[0] if text else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "not available"


def sources():
    rtl = ROOT / "rtl"
    return [str(rtl / l.strip()) for l in (rtl / "files.f").read_text().splitlines()
            if l.strip() and not l.strip().startswith("#")]


def main():
    start = time.monotonic()
    try:
        bench_seed = int(os.environ.get("BENCH_SEED", "") or str(DEFAULT_SEED), 0)
    except ValueError:
        print("BENCH_SEED must be an integer", file=sys.stderr)
        return 2
    env = dict(os.environ)
    if shutil.which("ccache") is None:
        # This Verilator install defaults to OBJCACHE=ccache; an empty value
        # makes its makefile compile directly when ccache is not installed.
        env["OBJCACHE"] = ""
    versions = {"verilator": tool_version(["verilator", "--version"]),
                "python": sys.version.split()[0]}
    results = []
    build_ok = False
    build_log = ""
    if shutil.which("verilator") is None:
        build_log = "verilator not found in PATH"
    else:
        shutil.rmtree(BUILD, ignore_errors=True)
        BUILD.mkdir(parents=True)
        cmd = ["verilator", "--binary", "--timing", "--assert", "-Wno-fatal",
               "-Wno-TIMESCALEMOD", "-Wno-ZERODLY", "-CFLAGS", "-O1", "-j", "8",
               "--top-module", "tb_aligner", "--Mdir", str(BUILD),
               *sources(), str(ROOT / "verif" / "tb_aligner.sv")]
        try:
            c = subprocess.run(cmd, text=True, capture_output=True, env=env, timeout=900)
            build_ok = c.returncode == 0 and (BUILD / "Vtb_aligner").exists()
            build_log = (c.stdout + c.stderr)[-4000:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            build_log = str(exc)
    results.append({"name": "build", "seed": bench_seed, "passed": build_ok})
    if not build_ok:
        print(build_log)

    idx = 0
    for name, nseeds in TESTS:
        for k in range(nseeds):
            idx += 1
            seed = (bench_seed * 1000003 + idx * 7919 + k) & 0x7FFFFFFF
            entry = {"name": name, "seed": seed, "passed": False}
            if build_ok:
                t0 = time.monotonic()
                try:
                    r = subprocess.run([str(BUILD / "Vtb_aligner"), f"+TEST={name}",
                                        f"+SEED={seed}"], text=True,
                                       capture_output=True, timeout=600)
                    out = r.stdout + r.stderr
                    entry["passed"] = (r.returncode == 0 and
                                       f"TB_RESULT PASS {name}" in out and
                                       "ERROR" not in out)
                    stats = [l for l in out.splitlines() if l.startswith("TB_STATS")]
                    if stats:
                        entry["stats"] = stats[-1]
                    if not entry["passed"]:
                        print(out[-3000:])
                except (OSError, subprocess.TimeoutExpired) as exc:
                    entry["error"] = str(exc)
                entry["elapsed_seconds"] = round(time.monotonic() - t0, 3)
            print(f"{'PASS' if entry['passed'] else 'FAIL'} {name} seed={seed}")
            results.append(entry)

    ok = all(t["passed"] for t in results)
    doc = {"task": "T01", "bench_seed": bench_seed, "passed": ok, "tests": results,
           "tool_versions": versions,
           "elapsed_seconds": round(time.monotonic() - start, 3)}
    (ROOT / "results.json").write_text(json.dumps(doc, indent=2) + "\n")
    print(f"OVERALL {'PASS' if ok else 'FAIL'} ({sum(t['passed'] for t in results)}/{len(results)})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
