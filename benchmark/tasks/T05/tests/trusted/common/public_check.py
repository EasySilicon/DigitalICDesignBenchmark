#!/usr/bin/env python3
"""Run an evaluator-owned public smoke test against a submission's fixed RTL ports.

This is a public demonstration, not the hidden scorer or a source of official points.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# Harbor mounts tests separately from the pristine public workspace.
# In a standalone task directory, both are siblings under the task root.
WORKSPACE = Path("/workspace") if ROOT == Path("/tests/trusted") else ROOT.parents[1] / "environment"
SUPPORTED = {f"T{i:02d}" for i in range(1, 11)}


def compile_smoke(command: list[str], build: Path, timeout: float):
    """Keep one deadline when working around the known empty VM_TRACE macro."""
    started = time.monotonic()
    compiled = subprocess.run(command, text=True, capture_output=True,
                              timeout=timeout, check=False)
    transcript = compiled.stdout + compiled.stderr
    if compiled.returncode and "--hierarchical" in command and \
            "error: #if with no expression" in transcript and "-DVM_TRACE=" in transcript:
        remaining = timeout - (time.monotonic() - started)
        if remaining > 0:
            retry_build = build / "trace_fallback"
            retry = command.copy()
            retry[retry.index("--Mdir") + 1] = str(retry_build)
            retry.insert(retry.index("--timing"), "--trace")
            compiled = subprocess.run(retry, text=True, capture_output=True,
                                      timeout=remaining, check=False)
            transcript += "\nKnown VM_TRACE compiler fallback:\n" + compiled.stdout + compiled.stderr
            build = retry_build
    return compiled, build, transcript


def public_dir(task: str) -> Path:
    return WORKSPACE / "public"


def sources_from_filelist(submission: Path) -> list[Path]:
    rtl = (submission / "rtl").resolve(strict=True)
    filelist = rtl / "files.f"
    paths = []
    for line_number, raw in enumerate(filelist.read_text().splitlines(), start=1):
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        relative = Path(entry)
        if relative.is_absolute() or ".." in relative.parts or entry.startswith("-"):
            raise ValueError(f"unsafe filelist entry at line {line_number}: {entry}")
        source = (rtl / relative).resolve(strict=True)
        if not source.is_relative_to(rtl) or source.suffix not in {".sv", ".v"}:
            raise ValueError(f"invalid RTL source at line {line_number}: {entry}")
        paths.append(source)
    if not paths or len(paths) != len(set(paths)):
        raise ValueError("rtl/files.f must list at least one unique RTL source")
    return paths


def run(task: str, submission: Path, seed: int, width: int, depth: int, n_inputs: int) -> dict:
    sources = sources_from_filelist(submission)
    tb = public_dir(task) / "tb.sv"
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f"ic_bcmk_{task}_") as build_dir:
        binary_dir = Path(build_dir)
        compile_cmd = [
            "verilator", "--binary", "--timing", "--assert", "-Wno-fatal",
            "-j", "4", "--top-module", f"tb_{task}", "--Mdir", str(binary_dir),
            f"-I{ROOT}",
            f"-I{(submission / 'rtl').resolve()}",
            *map(str, sources), str(tb),
        ]
        if task == "T10":
            compile_cmd.insert(2, "--hierarchical")
        if task in {"T02", "T05"}:
            compile_cmd[1:1] = [f"-GWIDTH={width}", f"-GDEPTH={depth}"]
        elif task == "T04":
            compile_cmd[1:1] = [f"-GWIDTH={width}", f"-GN={n_inputs}"]
        compiled, binary_dir, compile_log = compile_smoke(
            compile_cmd, binary_dir, 600 if task == "T10" else 180)
        if compiled.returncode:
            return {"task": task, "passed": False, "phase": "compile",
                    "elapsed_seconds": round(time.monotonic() - start, 3),
                    "log_tail": compile_log[-8000:]}
        binary = binary_dir / f"Vtb_{task}"
        executed = subprocess.run([str(binary), f"+SEED={seed}"], text=True,
                                  capture_output=True,
                                  timeout=180 if task == "T10" else 60, check=False)
        return {"task": task, "passed": executed.returncode == 0 and
                f"PUBLIC_PASS {task}" in executed.stdout, "phase": "run",
                "seed": seed,
                "parameters": ({"WIDTH": width, "DEPTH": depth} if task in {"T02", "T05"} else
                               {"WIDTH": width, "N": n_inputs} if task == "T04" else {}),
                "elapsed_seconds": round(time.monotonic() - start, 3),
                "log_tail": (executed.stdout + executed.stderr)[-8000:]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=sorted(SUPPORTED))
    parser.add_argument("submission", type=Path,
                        help="submission root containing rtl/files.f")
    parser.add_argument("--seed", type=int, default=20260925)
    parser.add_argument("--width", type=int, choices=[8, 32], default=8)
    parser.add_argument("--depth", type=int, choices=[3, 8, 16],
                        help="FIFO depth (default: 3 for T02, 8 for T05). T05 accepts 8 or 16.")
    parser.add_argument("--n-inputs", type=int, choices=[4, 8], default=4)
    args = parser.parse_args()
    default_depth = 8 if args.task == "T05" else 3
    depth = default_depth if args.depth is None else args.depth
    if args.task == "T05" and depth == 3:
        parser.error("T05 depth must be 8 or 16")
    try:
        result = run(args.task, args.submission, args.seed, args.width, depth, args.n_inputs)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        result = {"task": args.task, "passed": False, "phase": "infrastructure",
                  "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
