#!/usr/bin/env python3
"""Grade a frozen runner task or evaluate a submission with this checkout."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

import yaml

# Some frozen judges still import their peers as standalone modules.
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path[:0] = [str(REPO), str(HERE)]

from benchmark.runner import SuiteRunner, load_config
from benchmark.runner.config import MountConfig, readonly_mounts
from benchmark.runner.container import DeliveryConfig
from benchmark.runner.orchestrator import SNAPSHOT_DIRS, inventory
from evaluator.grading import Trial, grade
from evaluator.task_registry import TASKS


def setup_worker():
    os.environ["PYTHONPATH"] = os.pathsep.join((str(REPO), str(HERE)))
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ.setdefault("OBJCACHE", "")


def frozen(args):
    config = load_config(args.config)
    root = config.trial_root
    manifest = json.loads((root / "run_manifest.json").read_text())
    if hashlib.sha256(config.path.read_bytes()).hexdigest() != manifest["config_sha256"]:
        raise ValueError("trial configuration changed")
    directory = root / "tasks" / args.task
    if args.task not in manifest["task_order"] or not (directory / "agent_result.json").is_file():
        raise ValueError("task has not been submitted in this trial")
    if args.worker:
        if config.grader.command or REPO != (root / "frozen/ic_bcmk").resolve():
            raise ValueError("built-in worker must run from the trial snapshot")
        setup_worker()
        return grade(Trial.from_config(config, args.task, manifest), TASKS[args.task])
    runner = SuiteRunner(config)
    runner.initialize()
    task = next(t for t in runner.tasks if t["id"] == args.task)
    report = runner.grade(task, directory)
    runner._summary()
    return report


def local_environment(args, submission, output):
    # Read only deployment settings. Never instantiate an Agent or run a site command.
    data, base = {}, Path.cwd()
    if args.environment:
        path = args.environment.resolve(strict=True)
        data, base = yaml.safe_load(path.read_text()), path.parent
        if not isinstance(data, dict) or not isinstance(data.get("grader", {}), dict):
            raise ValueError("invalid evaluation environment YAML")
    grader = data.get("grader", {})

    def location(option, fallback):
        if option is not None:
            return option.expanduser().resolve()
        return (base / Path(fallback).expanduser()).resolve() if fallback else None

    orfs = location(args.orfs_root, data.get("orfs_root"))
    if not orfs or not (orfs / "flow/Makefile").is_file():
        raise ValueError("full grading requires --orfs-root with flow/Makefile or an equivalent environment")
    compiler = location(args.t10_compiler_root, grader.get("t10_compiler_root"))
    if args.task == "T10" and compiler and not os.access(compiler / "bin/verilator", os.X_OK):
        raise ValueError("T10 compiler root lacks an executable bin/verilator")
    lock = location(args.lock, grader.get("lock")) or orfs / ".ic-bcmk-grade.lock"
    if any(lock.is_relative_to(p) for p in (submission, REPO, output)):
        raise ValueError("the physical lock must be outside the submission, repository and output")
    mounts = (readonly_mounts(data, base) if "readonly_mounts" in data
              else (MountConfig(Path("/usr"), "/usr"),))
    delivery = DeliveryConfig(data.get("image", "ubuntu:24.04"),
                              data.get("tool_path", "/usr/local/bin:/usr/bin:/bin"),
                              mounts, (submission, output, REPO))
    for mount in mounts:
        if not mount.source.exists() or any(mount.source.is_relative_to(p) for p in delivery.protected_roots):
            raise ValueError(f"invalid replay tool mount: {mount.source}")
    return dict(delivery=delivery, orfs_root=orfs, t10_compiler_root=compiler), lock


def standalone(args):
    submission = args.submission.expanduser().resolve(strict=True)
    output = args.output.expanduser().resolve()
    if not submission.is_dir() or not (submission / "rtl").is_dir():
        raise ValueError("--submission must point to the answer directory containing rtl/")
    if any(output.is_relative_to(p) or p.is_relative_to(output) for p in (submission, REPO)):
        raise ValueError("output must be separate from the repository and submission")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("use a new or empty output directory")
    options, lock = ({}, None) if args.functional_only else local_environment(args, submission, output)
    trial = Trial.from_paths(args.task, REPO, submission, output, args.elapsed_seconds, **options)
    output.mkdir(parents=True, exist_ok=True)
    # Reserve an empty output even if two invocations passed the path check together.
    with (output / "evaluation.json").open("x") as stream:
        hashes = {f"{d}/{k}": v for d in SNAPSHOT_DIRS for k, v in inventory(REPO / d).items()}
        digest = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        json.dump(dict(task_id=args.task, evaluator_sha256=digest, functional_only=args.functional_only,
                       elapsed_seconds=trial.elapsed, timing_source="provided" if trial.elapsed is not None
                       else "unavailable"), stream, indent=2)
    setup_worker()
    if args.functional_only:
        return grade(trial, TASKS[args.task], functional_only=True)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        return grade(trial, TASKS[args.task])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="original runner YAML for frozen grading")
    source.add_argument("--submission", type=Path, help="answer directory for independent grading")
    parser.add_argument("--task", choices=TASKS, required=True)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    group = parser.add_argument_group("independent grading")
    group.add_argument("--output", type=Path, help="new or empty directory outside the checkout and answer")
    group.add_argument("--functional-only", action="store_true", help="skip delivery, PPA and time points")
    group.add_argument("--elapsed-seconds", type=float, help="recorded development time, if known")
    group.add_argument("--environment", type=Path, help="tool settings from a local YAML, no agent required")
    group.add_argument("--orfs-root", type=Path)
    group.add_argument("--lock", type=Path, help="machine-wide physical grading lock")
    group.add_argument("--t10-compiler-root", type=Path)
    args = parser.parse_args()
    physical = (args.orfs_root, args.lock, args.t10_compiler_root, args.environment, args.elapsed_seconds)
    if args.config and (args.output or args.functional_only or any(v is not None for v in physical)):
        parser.error("independent options require --submission")
    if args.submission and (args.worker or not args.output):
        parser.error("--submission requires --output and cannot be a runner worker")
    if args.functional_only and any(v is not None for v in physical):
        parser.error("--functional-only takes no timing or physical options")
    try:
        report = frozen(args) if args.config else standalone(args)
    except (ValueError, OSError, yaml.YAMLError) as error:
        parser.error(str(error))
    keys = ("task_id", "status", "functional_total", "ppa_score", "time_score", "score_without_time", "display_score")
    print(json.dumps({k: report[k] for k in keys if k in report}))


if __name__ == "__main__":
    main()
