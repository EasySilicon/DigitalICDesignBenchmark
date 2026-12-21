"""Native Harbor verifier. Run inside a fresh, offline verifier container only."""
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def submission_from_artifacts(workspace, public, dest):
    """Restore pristine inputs and overlay only the allowlisted handoff."""
    marker = workspace / ".complete"
    if workspace.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise RuntimeError("Harbor did not collect the complete submission")
    elapsed = float(marker.read_text())
    if not math.isfinite(elapsed) or elapsed < 0:
        raise ValueError("invalid candidate clock")
    shutil.copytree(public, dest, ignore=lambda folder, names:
                    {"rtl", "verif", "LICENSE.upstream"}.intersection(names) if Path(folder) == public else set())
    for name in ("rtl", "verif", "README.md", "run.sh", "results.json", "LICENSE.upstream"):
        source, target = workspace / name, dest / name
        if source.is_symlink():
            raise ValueError("linked deliverable")
        if name in ("rtl", "verif"):
            target.mkdir()
            if not source.exists():
                continue
            if not source.is_dir() or any(p.is_symlink() or not (p.is_dir() or p.is_file())
                                          for p in source.rglob("*")):
                raise ValueError("invalid artifact tree")
            shutil.copytree(source, target, dirs_exist_ok=True)
        elif source.is_file():
            shutil.copy2(source, target)
        elif source.exists():
            raise ValueError("invalid artifact file")
    return elapsed


def reward(report, task):
    if report.get("task_id") != task or report.get("status") not in ("scored", "scored_candidate_failure"):
        raise ValueError("no final V1 score, see report.json")
    points = report["display_score"]
    if type(points) not in (int, float) or not 0 <= points <= 125:
        raise ValueError("invalid V1 score")
    return points / 125


def replay(trial):
    """Run candidate self-checks without access to tests, logs or the grading workspace."""
    from evaluator.common.delivery_check import DEFAULT_DELIVERY_SEEDS
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        base.chmod(0o755)
        check = base / "check"
        check.mkdir()
        for relative in ("common/delivery_check.py", "common/delivery_policy.py", "public_check.py"):
            shutil.copy2(ROOT / "evaluator" / relative, check)
        work = base / "workspace"
        shutil.copytree(trial.submission, work)
        shutil.chown(work, user="candidate")
        for path in work.rglob("*"):
            shutil.chown(path, user="candidate")
        result = subprocess.run([sys.executable, "-EsB", check / "delivery_check.py", trial.task, work],
                                cwd=work, stdout=subprocess.PIPE, text=True, timeout=4000,
                                user="candidate", group="candidate", extra_groups=[],
                                env={**{k: os.environ[k] for k in ("PATH", "VERILATOR_ROOT", "OBJCACHE", "LANG")
                                        if k in os.environ}, "HOME": "/home/candidate"})
        if result.returncode not in (0, 1):
            result.check_returncode()
        report = json.loads(result.stdout)
        if (report["task_id"] != trial.task or report["delivery_qualified"] is not (result.returncode == 0)
                or tuple(report["delivery_seeds"]) != DEFAULT_DELIVERY_SEEDS or report["replays_per_seed"] != 2):
            raise ValueError("invalid delivery replay result")
        return report


def main(task):
    sys.path.insert(0, str(ROOT))
    from evaluator.common.grading import Trial, grade
    from evaluator.tasks.registry import TASKS

    logs = Path("/logs/verifier")
    logs.mkdir(parents=True, exist_ok=True)
    for path in (Path("/logs"), Path("/tests"), Path("/dicd-answer")):
        shutil.chown(path, user="root", group="root")
        path.chmod(0o700)
    for name in ("vendor", "env"):
        (ROOT / name).symlink_to(Path("/opt/dicd") / name)
    public = Path("/workspace")
    task_root = ROOT / "benchmark/tasks" / task
    task_root.mkdir(parents=True)
    (task_root / "environment").symlink_to(public / "benchmark/tasks" / task)
    if task == "T09":
        (ROOT / "evaluator/act4_elfs").symlink_to(public / "evaluator/act4_elfs")
    os.chdir(ROOT)
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        submission = temp / "submission"
        elapsed = submission_from_artifacts(Path("/dicd-answer"), public, submission)
        out = temp / "grade"
        out.mkdir()
        trial = Trial.from_paths(task, ROOT, submission, out, orfs_root=Path("/opt/orfs"),
                                 t10_compiler_root=Path("/opt/netlist"), container=True)
        trial = replace(trial, elapsed=min(elapsed, trial.limit))
        try:
            report = grade(trial, TASKS[task], replay=replay)
            (logs / "report.json").write_text(json.dumps(report, indent=2) + "\n")
            (logs / "reward.txt").write_text(f"{reward(report, task)}\n")
        except Exception:
            for path in sorted(out.rglob("*.log"), key=lambda p: p.stat().st_mtime)[-4:]:
                with path.open("rb") as f:
                    f.seek(max(0, path.stat().st_size - 3000))
                    print(path.name, f.read().decode(errors="replace"), file=sys.stderr)
            raise


if __name__ == "__main__":
    main(sys.argv[1])
