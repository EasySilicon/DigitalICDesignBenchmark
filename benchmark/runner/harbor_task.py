"""Synchronize standalone Harbor tasks with the canonical V1 grader and public kit."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import tempfile

from benchmark.runner.prepare_trial import ROOT, copy_file, prepare

TASKS = tuple(f"T{i:02}" for i in range(1, 11))
COMMON = (
    "benchmark/manifest.yaml",
    "evaluator/public_check.py", "evaluator/harbor_grade.py", "evaluator/tasks/registry.py",
    "evaluator/common/delivery_check.py", "evaluator/common/delivery_policy.py",
    "evaluator/common/score_rules.json", "evaluator/common/scoring.py", "evaluator/common/grading.py",
    "evaluator/physical/aggregate.py", "evaluator/physical/budget.py", "evaluator/physical/grading.py",
    "evaluator/physical/power_budget.py", "evaluator/physical/power.py", "evaluator/physical/route.py",
    "evaluator/physical/slang_frontend.py", "evaluator/physical/yosys_slang.py",
)
EXTRA = {
    "T01": ("power_vectors.py",),
    "T05": ("cdc.py",),
    "T08": ("stress.py",),
    "T09": ("elf_image.py", "oracle.py", "reset.py",
            "sail_commit.py", "spec.py", "timing.py", "wait.py"),
    "T10": ("fast_oracle.py", "power_vectors.py", "range_cases.py", "score_evidence.py",
            "structure.py", "vectors.py"),
}


def inputs(task):
    yield from COMMON
    for name in ("check.py", *EXTRA.get(task, ())):
        yield f"evaluator/tasks/{task}/{name}"
    benches = {
        "T08": ("tb_acceptance", "tb_power", "tb_stress"),
        "T09": ("t09_timing_tb",),
        "T10": ("tb_hidden_T10_reset", "tb_hidden_T10_stream"),
    }.get(task, (task.lower() + "_hidden_tb",))
    for bench in benches:
        yield f"evaluator/hidden/{task}/{bench}.sv"
    if task == "T10":
        yield "evaluator/reference/T10/qualification.json"
    physical = {
        "T08": "mapping.py power.py sram.py sram_libmap.txt sram_map.v sram_stub.v",
        "T10": ("activity.py cell_area.tcl check_connectivity.py check_connectivity_full.py "
                "full_geometry.py gate.py gate_helpers.py import_saif_activity.tcl inputs.py "
                "measure.py merge_pe_saif.py pe_geometry.tcl power.py power_gate.sdc resources.py "
                "route.py saif_activity.py saif_window.py scheduler.py scoring.py staged_gate_build.py"),
    }
    for file in physical.get(task, "").split():
        yield f"evaluator/physical/{task}/{file}"


def cpu_inputs(trusted):
    """Use the frozen program inventories, excluding build sources and public ELFs."""
    for folder in ("oracles/act4", "programs/directed", "programs/random", "programs/spec"):
        relative = Path("evaluator/t09_data") / folder
        source, dest = ROOT / relative, trusted / relative
        copy_file(source, dest, "MANIFEST.json")
        manifest = json.loads((dest / "MANIFEST.json").read_text())
        for case in manifest.get("cases", manifest.get("oracles")):
            for key in ("elf", "oracle", "oracle_path"):
                if key in case:
                    digest = case["elf_sha256" if key == "elf" else "oracle_sha256"]
                    copy_file(source, dest, case[key], digest)


def render(task, dest):
    package = dest / task
    public = package / "environment"
    prepare(task, public)
    rules = public / "benchmark/README.md"
    text = rules.read_text().replace("its entire `task.md`", "the full Harbor instruction")
    start = text.index("The runner writes TRIAL_CLOCK.json")
    rules.write_text(text[:start] + "Harbor enforces the task deadline. " + text[text.index("Coding,", start):])
    shutil.rmtree(public / "benchmark/tasks")
    for name in ("rtl", "verif"):
        shutil.rmtree(public / name)
    for path in public.iterdir():
        if path.is_file():
            path.unlink()
    trusted = package / "tests/trusted"
    for item in inputs(task):
        copy_file(ROOT, trusted, item)
    # Each verifier needs just its own reference, without build-host report paths.
    baseline = Path("benchmark/ppa-baselines.json")
    data = json.loads((ROOT / baseline).read_text())
    reference = data["tasks"][task]
    for row in reference["per_seed"]:
        row.pop("route_record", None)
        row.pop("power_record", None)
    data["tasks"] = {task: reference}
    (trusted / baseline).write_text(json.dumps(data, indent=2) + "\n")
    if task == "T09":
        cpu_inputs(trusted)
    script = package / "tests/test.sh"
    script.write_text(f"""#!/bin/bash
set -eu
bash /workspace/setup.sh
exec python3 -I -B /tests/trusted/evaluator/harbor_grade.py {task}
""")
    script.chmod(0o755)
    (public / "setup.sh").write_text(f"""#!/bin/bash
set -eu
cd "$(dirname "$0")"
task=benchmark/tasks/{task}
mkdir -p "$task" rtl verif
cp -r public "$task/"
if [ -d starter ]; then
    cp -r starter starter.sha256 "$task/"
    cp -r starter/rtl starter/LICENSE.upstream .
fi
if [ -f ppa-policy-v16.json ]; then cp ppa-policy-v16.json "$task/"; fi
""")
    return package


def sync(task, write):
    target = ROOT / "benchmark/tasks" / task
    with tempfile.TemporaryDirectory() as tmp:
        package = render(task, Path(tmp))
        for name in ("tests/test.sh", "tests/trusted", "environment/setup.sh", "environment/evaluator", "environment/benchmark"):
            path = target / name
            src = package / name
            if write:
                if path.is_dir():
                    shutil.rmtree(path)
                if src.is_dir():
                    shutil.copytree(src, path)
                else:
                    shutil.copy2(src, path)
            elif inventory(src) != inventory(path):
                raise ValueError(f"stale Harbor package: {path}")


def inventory(path):
    paths = path.rglob("*") if path.is_dir() else [path]
    return {p.relative_to(path): (p.stat().st_mode & 0o111, p.read_bytes())
            for p in paths if p.is_file() and p.suffix != ".pyc"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    for task in TASKS:
        sync(task, args.write)
