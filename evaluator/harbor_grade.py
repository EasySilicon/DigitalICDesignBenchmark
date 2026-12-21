"""Run the V1 evaluator on the host and return the final score to Harbor."""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def submission_from_artifacts(task, artifacts, dest, language="en"):
    """Restore trusted public materials, then overlay only the collected deliverables."""
    workspace = artifacts / "dicd-answer"
    if workspace.is_symlink() or artifacts.is_symlink():
        raise ValueError("linked artifact directory")
    entries = json.loads((artifacts / "manifest.json").read_text())
    marker = workspace / ".complete"
    collected = [entry["status"] for entry in entries if entry["source"] == "/dicd-answer"]
    if collected != ["ok"] or marker.is_symlink() or not marker.is_file():
        raise RuntimeError("Harbor did not collect the complete submission")
    from benchmark.runner.prepare_trial import prepare

    prepare(task, dest, language=language)
    for name in ("rtl", "verif", "README.md", "run.sh", "results.json", "LICENSE.upstream"):
        source, target = workspace / name, dest / name
        if name in ("rtl", "verif"):
            shutil.rmtree(target)
            target.mkdir()
        else:
            target.unlink(missing_ok=True)
        if source.is_symlink():
            raise ValueError("linked deliverable")
        if not source.exists():
            continue
        if name in ("rtl", "verif"):
            if not source.is_dir() or any(p.is_symlink() or not (p.is_dir() or p.is_file())
                                          for p in source.rglob("*")):
                raise ValueError("invalid artifact tree")
            shutil.copytree(source, target, dirs_exist_ok=True)
        elif source.is_file():
            shutil.copy2(source, target)
        else:
            raise ValueError("invalid artifact file")


def reward(report, task):
    if report.get("task_id") != task or report.get("status") not in ("scored", "scored_candidate_failure"):
        raise ValueError("no final V1 score, see report.json")
    points = report["display_score"]
    if type(points) not in (int, float) or not 0 <= points <= 125:
        raise ValueError("invalid V1 score")
    return points / 125


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("--submission", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--environment", type=Path)
    parser.add_argument("--elapsed-seconds", type=float)
    parser.add_argument("--functional-only", action="store_true")
    args = parser.parse_args()
    command = [sys.executable, str(ROOT / "evaluator/grade.py"), "--task", args.task,
               "--submission", str(args.submission), "--output", str(args.output)]
    if args.functional_only:
        command.append("--functional-only")
    else:
        if not args.environment or args.elapsed_seconds is None or not math.isfinite(args.elapsed_seconds):
            parser.error("full V1 verification requires --environment and --elapsed-seconds")
        command.extend(["--environment", str(args.environment), "--elapsed-seconds", str(args.elapsed_seconds)])
    subprocess.run(command, check=True)
    if not args.functional_only:
        report = json.loads((args.output / "report.json").read_text())
        (args.output / "reward.txt").write_text(f"{reward(report, args.task)}\n")


if __name__ == "__main__":
    main()
