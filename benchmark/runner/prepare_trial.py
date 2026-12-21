#!/usr/bin/env python3
"""Create one blind, public-only contestant workspace for a benchmark task."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
CPU_PUBLIC = (
    "cpu_elf_check.py",
    "elf_image.py",
    "make_cpu_smoke.py",
    "cpu_latency_check.py",
    "verify_act4_artifacts.py",
)
EXTRA_TASK_FILES = {
    "T08": ("starter.sha256",),
    "T09": ("public/tb_cpu_elf.sv",),
    "T10": ("ppa-policy-v16.json", "public/matmul_oracle.py"),
}


def copy_file(source: Path, target: Path, name: str, digest: str | None = None) -> None:
    """Copy one named public input, including files listed by a frozen inventory."""
    path = source / name
    if (Path(name).is_absolute() or ".." in Path(name).parts or not path.is_file()
            or path.resolve() != source.resolve() / name):
        raise ValueError(f"invalid public input: {name}")
    if digest is not None and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"public input hash mismatch: {name}")
    (target / name).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target / name)


def copy_public_task_materials(task: str, destination: Path, *, language: str = "en") -> None:
    """Copy only shared rules and the selected task's public materials."""
    benchmark = destination / "benchmark"
    copy_file(ROOT / "benchmark", benchmark, "candidate-rules.md")
    (benchmark / "candidate-rules.md").rename(benchmark / "README.md")

    source = ROOT / "benchmark/tasks" / task
    target = benchmark / "tasks" / task
    spec = "instruction.zh-CN.md" if language == "original" else "instruction.md"
    copy_file(source, target, spec)
    card = (target / spec).rename(target / "task.md")
    # In the prepared V1 workspace the public files sit next to task.md.
    text = card.read_text().replace("](environment/benchmark/", "](../../")
    text = text.replace("](environment/evaluator/", "](../../../evaluator/")
    card.write_text(text.replace("](environment/", "]("))
    source = source / "environment"
    if source.is_symlink():
        raise ValueError("invalid public environment")
    for name in ("public/tb.sv", *EXTRA_TASK_FILES.get(task, ())):
        copy_file(source, target, name)
    if task == "T08":
        for line in (target / "starter.sha256").read_text().splitlines():
            digest, name = line.split()
            entry = Path(name)
            if name not in {"starter/LICENSE.upstream", "starter/rtl/files.f"} and not (
                    entry.parent == Path("starter/rtl") and entry.suffix in {".v", ".sv"}):
                raise ValueError(f"invalid starter path: {name}")
            copy_file(source, target, name, digest)

    if task == "T09":
        copy_file(ROOT / "benchmark", benchmark, "sources.lock.yaml")
        elfs = ROOT / "evaluator/act4_elfs"
        public_elfs = destination / "evaluator/act4_elfs"
        for name in ("MANIFEST.json", "SAIL_RESULTS.json", "LICENSE-APACHE"):
            copy_file(elfs, public_elfs, name)
        inventory = json.loads((public_elfs / "MANIFEST.json").read_text())
        for row in inventory["elfs"]:
            if not row["path"].endswith(".elf"):
                raise ValueError("invalid ACT4 ELF path")
            copy_file(elfs, public_elfs, row["path"], row["sha256"])
        config = Path("benchmark/cpu/act4")
        copy_file(ROOT / config, destination / config, "README.md")
        for name, digest in inventory["config_sha256"].items():
            copy_file(ROOT / config, destination / config, name, digest)


def prepare(task: str, destination: Path, *, time_limit_minutes: int | None = None,
            orfs_root: Path | None = None, language: str = "en") -> dict:
    if language not in {"original", "en"}:
        raise ValueError("language must be original or en")
    if orfs_root is not None and task not in ('T08', 'T09', 'T10'):
        raise ValueError('The public EDA kit currently supports T08, T09 and T10')
    manifest = yaml.safe_load((ROOT / "benchmark/manifest.yaml").read_text())
    row = next((item for item in manifest["tasks"] if item["id"] == task), None)
    if row is None:
        raise ValueError(f"unknown task {task}")
    original_minutes = row['time_limit_minutes']
    if time_limit_minutes is not None:
        if task != 'T08' or type(time_limit_minutes) is not int or time_limit_minutes <= 0:
            raise ValueError('positive whole-minute trial overrides are supported only for T08')
        row = {**row, 'time_limit_minutes': time_limit_minutes}
    destination = destination.resolve()
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f"destination is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    copy_public_task_materials(task, destination, language=language)
    if task == 'T08' and time_limit_minutes is not None:
        path = destination / "benchmark/tasks/T08/task.md"
        text = path.read_text()
        replacements = (
            (f"{original_minutes} 分钟", f"{time_limit_minutes} 分钟"),
            (f"{original_minutes * 60:,} 秒", f"{time_limit_minutes * 60:,} 秒"),
        ) if language == "original" else (
            (f"Budget: {original_minutes} minutes", f"Budget: {time_limit_minutes} minutes"),
            (f"{original_minutes}-minute budget", f"{time_limit_minutes}-minute budget"),
            (f"{original_minutes * 60:,} seconds", f"{time_limit_minutes * 60:,} seconds"),
        )
        for old, new in replacements:
            if old not in text:
                raise ValueError(f"missing trial-budget anchor in task.md: {old}")
            text = text.replace(old, new)
        path.write_text(text)
    copy_file(ROOT / "evaluator", destination / "evaluator", "public_check.py")
    if task == "T09":
        for name in CPU_PUBLIC:
            copy_file(ROOT / "evaluator/tasks/T09", destination / "evaluator", name)
    if task == "T08":
        public_task = destination / "benchmark/tasks/T08"
        shutil.copytree(public_task / "starter/rtl", destination / "rtl")
        shutil.copy2(public_task / "starter/LICENSE.upstream",
                     destination / "LICENSE.upstream")
    else:
        (destination / "rtl").mkdir()
    (destination / "verif").mkdir()
    token_instruction = "with token usage recorded but no token hard limit."
    prompt = f"""You are the sole candidate Agent for benchmark task {task}. This is a fresh conversation and an independent working directory. You have {row['time_limit_minutes']} minutes of wall clock time {token_instruction} Use only public materials copied into this directory and installed local tools. Do not inspect other repositories or directories for benchmark reference RTL, hidden tests, answers, or scoring code.

Read `benchmark/tasks/{task}/task.md` in full, including acceptance and scoring. Follow the shared verification and delivery contract in `benchmark/README.md`. Deliver synthesizable RTL in `rtl/`, `rtl/files.f`, a self-checking verification environment in `verif/`, an executable `run.sh`, and `README.md` documenting tests, limitations, design choices, and a PPA optimization comparison with measured results or attempted tool commands. Correctness has priority over PPA, and PPA over completion time.

Build your own independent scoreboard, directed edge cases, and randomized checks appropriate to the task. The copied public evaluator is a smoke test only. Run `python3 evaluator/public_check.py {task} .` and your own checks. Make `run.sh` deterministic under `BENCH_SEED` and write `results.json` in the required contract format.

Finish by summarizing your deliverables, exact test results, and known limitations. Do not claim a formal benchmark score; the evaluator will score it separately.
"""
    if task == "T08":
        prompt += """
T08 is a frozen brownfield task: modify the supplied buggy RTL. Its
task.md overrides the shared rules. Functional maximum is 50;
routed PPA has a frozen three-seed 1 GHz reference and contributes up to 70 points.
Do not fabricate PPA points or an official /125 score. Attempt local synthesis
and document the actual results; the evaluator independently measures routed PPA.
Read task.md section 1.5 for the SRAM physical policy. Generic synthesizable
FIFO arrays are sufficient; manual macro instantiation or library downloads
are not required. Preserve capacity, read/valid alignment and stall retention.
The 1 GHz physical target does not replace the functional GMII clock profile.

No Agent Skills are supplied. Do not discover, load or install Skills. Direct
web-search/fetch tools are disabled; do not download this repository or upstream
answers through other tools. Use the copied self-contained specification and
local tools. Do not use other model Agents. Keep your session persistent.
The clock starts only when the runner releases the start gate. Read
TRIAL_CLOCK.json for the deadline and check remaining time periodically.
Compilation, simulation and EDA runs count toward your development time.
Host preparation and independent grading are excluded.
"""
    if language == "en":
        prompt += "\nLanguage: English.\n"
    (destination / "PROMPT.md").write_text(prompt)
    if orfs_root is not None:
        if not __package__:
            sys.path.insert(0, str(ROOT))
        from benchmark.runner.public_eda import prepare_public_eda
        prepare_public_eda(destination.parent, orfs_root, task)
    return {"task": task, "destination": str(destination),
            "time_limit_minutes": row["time_limit_minutes"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=[f"T{i:02d}" for i in range(1, 11)])
    parser.add_argument("destination", type=Path)
    parser.add_argument("--orfs-root", type=Path, help="supply the public T08/T09/T10 EDA kit")
    parser.add_argument("--language", choices=("original", "en"), default="en")
    args = parser.parse_args()
    print(prepare(args.task, args.destination, orfs_root=args.orfs_root, language=args.language))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
