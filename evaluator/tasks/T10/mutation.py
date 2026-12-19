#!/usr/bin/env python3
"""Qualify independent T10 v16 faults with the hidden streaming checker."""

from __future__ import annotations

if __name__ == "__main__" and not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import argparse
import hashlib
import json
import re
import shutil
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from evaluator.physical.aggregate import source_hash
from evaluator.public_check import sources_from_filelist
from evaluator.tasks.T10.check import functional_passed, run_stream, stream_cases

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "reference/T10"
TOP = "npu_systolic_matmul_16x16.sv"
PE = "mm_pe.sv"


@dataclass(frozen=True)
class Mutation:
    name: str
    requirement: str
    filename: str
    original: str
    replacement: str
    modes: tuple[int, ...] = ()


MUTATIONS = (
    Mutation("boundary_bubble", "continuous block initiation", TOP,
             "assign in_ready = in_blk | (fcount <= 7'(DEPTH - RESERVE));",
             "logic was_in_blk;\n"
             "  always_ff @(posedge clk or negedge rst_n)\n"
             "    if (!rst_n) was_in_blk <= 1'b0;\n"
             "    else was_in_blk <= in_blk;\n"
             "  assign in_ready = in_blk | (!was_in_blk && (fcount <= 7'(DEPTH - RESERVE)));"),
    Mutation("fp4_three_rows", "steady four-row output", TOP,
             "fifo_v[wptr] <= pv;", "fifo_v[wptr] <= pv & 4'b0111;"),
    Mutation("wrong_block_id", "block identity", TOP,
             "out_block_id[16*s +: 16] = head_d[SLOTW*s + ROWW +: 16];",
             "out_block_id[16*s +: 16] = head_d[SLOTW*s + ROWW +: 16] ^ 16'h8000;"),
    Mutation("wrong_row_index", "row ordering", TOP,
             "out_row[4*s +: 4]       = head_d[SLOTW*s + ROWW + 16 +: 4];",
             "out_row[4*s +: 4]       = head_d[SLOTW*s + ROWW + 16 +: 4] + 4'd1;"),
    Mutation("truncate_a_bus", "complete A 1024-bit input", TOP,
             "i_a[64*r +: 64]", "{32'b0, i_a[64*r +: 32]}"),
    Mutation("rotate_b_columns", "B column packing", TOP,
             "i_b[64*r +: 64]", "i_b[64*((r+1)%16) +: 64]"),
    Mutation("b_scale_from_a", "independent A/B MX scales", TOP,
             "i_sb[8*v +: 8] <= half ? bsc[8*(2*v+1) +: 8] : bsc[8*(2*v) +: 8];",
             "i_sb[8*v +: 8] <= half ? asc[8*(2*v+1) +: 8] : asc[8*(2*v) +: 8];",
             (7, 8, 9)),
    Mutation("late_scale_group", "MX 32-element scale boundary", TOP,
             "w16 ? cur_cnt[3] : (w4 ? cur_cnt[1] : cur_cnt[2])",
             "(cur_cnt > ((wm1 >> 1) + 4'd1))", (7, 8, 9)),
    Mutation("fp4_wrong_sign", "FP4 E2M1 sign bit", PE,
             "m_e2m1 & (xa[3] ^ xb[3])", "m_e2m1 & (xa[2] ^ xb[2])", (6, 9)),
    Mutation("e4m3_wrong_nan", "FP8 E4M3 NaN encoding", PE,
             "na = (xa[6:0] == 7'h7f);  nb = (xb[6:0] == 7'h7f);",
             "na = (xa[6:0] == 7'h7e);  nb = (xb[6:0] == 7'h7e);", (4, 7)),
    Mutation("unsigned_int8", "signed INT8 multiplication", PE,
             "opa16_1[j] <= {{9{xa[7]}}, xa[7:0]};\n"
             "        opb16_1[j] <= {{9{xb[7]}}, xb[7:0]};",
             "opa16_1[j] <= {9'b0, xa[7:0]};\n"
             "        opb16_1[j] <= {9'b0, xb[7:0]};", (0,)),
    Mutation("reset_leaks_results", "reset discards in-flight blocks", TOP,
             "fcount <= 7'd0;", "fcount <= fcount;"),
    Mutation("broken_a_forward", "horizontal PE forwarding", PE,
             "a_out  <= a_in;", "a_out  <= b_in;"),
    Mutation("metadata_each_beat", "first-beat-only metadata", TOP,
             "i_mode  <= cur_mode;", "i_mode  <= mode;"),
)


def materialize(mutation: Mutation, reference: Path, work_root: Path) -> Path:
    rtl = (reference / "rtl").resolve(strict=True)
    sources = sources_from_filelist(reference)
    target = rtl / mutation.filename
    if target not in sources or target.read_text().count(mutation.original) != 1:
        raise ValueError(f"{mutation.name}: expected one unique source anchor in {target}")
    destination = work_root / "mutants" / f"T10_{mutation.name}" / "rtl"
    destination.mkdir(parents=True)
    shutil.copyfile(rtl / "files.f", destination / "files.f")
    for source in sources:
        output = destination / source.relative_to(rtl)
        output.parent.mkdir(parents=True, exist_ok=True)
        if source == target:
            output.write_text(source.read_text().replace(mutation.original, mutation.replacement, 1))
        else:
            shutil.copyfile(source, output)
    return destination.parent


def calibration_cases(seed: int, focused: bool):
    cases, phases = stream_cases(seed)
    if not focused:
        return cases, phases
    # Preserve corpus order. Exercise all groups, a steady four-row train
    # beyond the 64-cycle warmup and the drain before backpressure.
    selected = []
    counts = {}
    for i, (case, phase) in enumerate(zip(cases, phases)):
        key = (phase, case.group)
        limit = {0: 8, 7: 32, 11: 4}.get(phase, 0)
        if counts.get(key, 0) < limit:
            selected.append(i)
            counts[key] = counts.get(key, 0) + 1
    return [cases[i] for i in selected], [phases[i] for i in selected]


def witness(mutation: Mutation, result: dict, artifact: Path) -> str | None:
    """Require the expected observable fault, even for intentional DUT fatals."""
    if result.get("phase") not in ("run", "simulation-failed"):
        return None
    marker = re.fullmatch(r"MM_STREAM input_bubble_phases=([01]{14}) finished=(\d+)",
                          result.get("stream_line", ""))
    if not marker:
        return None
    failures = result["failures"]
    if mutation.name == "wrong_block_id":
        if "MM_END reason=unknown output tag" in result["log_tail"]:
            return "unknown output tag"
        return None
    if mutation.name in ("fp4_three_rows", "wrong_row_index"):
        if "MM_END reason=pre-backpressure phase did not drain" not in result["log_tail"]:
            return None
        log = (artifact / "simulation.log").read_text()
        if mutation.name == "wrong_row_index":
            first = re.search(r"^MM_ROW 0 (\d+) ", log, re.MULTILINE)
            if first and first[1] == "1" and "MM_CASE 0 0 " in log:
                return "row order violation in block 0"
        else:
            for row in failures:
                if row["mode"] in (6, 9) and "missing/duplicate output rows" in row["errors"]:
                    rows = re.findall(rf"^MM_ROW {row['case']} (\d+) ", log, re.MULTILINE)
                    if 0 < len(rows) < 16:
                        return f"FP4 block {row['case']} received {len(rows)} of 16 rows"
        return None
    if result["phase"] != "run" or int(marker[2]) != result["cases"]:
        return None
    if mutation.name == "reset_leaks_results":
        path = artifact / "reset_simulation.log"
        if result["reset_probe_passed"] is False and path.is_file() and \
                "output survived asynchronous reset" in path.read_text():
            return "output survived asynchronous reset"
        return None
    if mutation.name == "boundary_bubble":
        if "1" in marker[1] and any(f["protocol"] and not f["output"] for f in failures):
            return "input stall at block boundary"
        return None
    for row in failures:
        if mutation.modes and row["mode"] not in mutation.modes:
            continue
        for error in row["errors"]:
            if error.startswith("C["):
                return f"case {row['case']} mode {row['mode']} {error}"
    return None


def qualify(mutation: Mutation | None, submission: Path, work_root: Path,
            seed: int, focused: bool) -> dict:
    name = mutation.name if mutation else "control"
    artifact = work_root / "qualification" / "T10_mutation_logs" / name
    artifact.mkdir(parents=True)
    config = artifact / "pe.vlt"
    config.write_text("`verilator_config\nhier_block -module \"mm_pe\"\n")
    print(f"{name}: starting", flush=True)
    result = run_stream(submission, seed, artifact, *calibration_cases(seed, focused),
                        run_reset_probe=name in ("control", "reset_leaks_results"),
                        verilator_config=config)
    record = {"name": name, "source_sha256": source_hash(submission), "seed": seed,
              "cases": result.get("cases"), "phase": result["phase"],
              "structure_passed": result.get("structure", {}).get("passed"),
              "reset_probe_passed": result.get("reset_probe_passed")}
    if mutation:
        record["requirement"] = mutation.requirement
        record["witness"] = witness(mutation, result, artifact)
        record["caught"] = record["witness"] is not None
    else:
        record["passed"] = functional_passed(result)
    (artifact / "qualification.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"{name}: {record}", flush=True)
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=[m.name for m in MUTATIONS])
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--focused", action="store_true", help="use a short calibration stream")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--seed", type=int, default=20260925)
    parser.add_argument("--work-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.work_root.resolve()
    if root.is_relative_to(ROOT.parent):
        parser.error("--work-root must be outside the repository")
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if (root / "mutants").exists() or (root / "qualification").exists():
        parser.error("choose a fresh --work-root")
    frozen = json.loads((REFERENCE / "qualification.json").read_text())
    digest = source_hash(REFERENCE)
    if digest != frozen["source_sha256"] or any(
            hashlib.sha256((REFERENCE / path).read_bytes()).hexdigest() != expected
            for path, expected in frozen["files"].items()):
        parser.error("reference source differs from frozen T10 RTL")
    selected = [m for m in MUTATIONS if args.only in (None, m.name)]
    submissions = [(m, materialize(m, REFERENCE, root)) for m in selected]
    if args.generate_only:
        return 0
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(qualify, m, source, root, args.seed, args.focused)
                   for m, source in [(None, REFERENCE), *submissions]]
        control, *results = [f.result() for f in futures]
    caught = sum(row["caught"] for row in results)
    summary = {"reference_id": frozen["reference_id"], "reference_sha256": digest,
               "focused": args.focused, "control": control, "mutants": len(results),
               "caught": caught, "results": results}
    path = root / "qualification" / "T10_MUTATIONS.json"
    path.write_text(json.dumps(summary, indent=2) + "\n")
    return 0 if control["passed"] and caught == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
