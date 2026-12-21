"""Common host grading pipeline. Only the isolated delivery check runs run.sh."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
import json
import math
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import uuid

import yaml

from evaluator.physical.budget import save as atomic_json
from evaluator.common.delivery_check import DEFAULT_DELIVERY_SEEDS, GENERATED_ROOT_ENTRIES
from evaluator.common.delivery_policy import apply_to_score
from evaluator.physical.aggregate import source_hash
from evaluator.common.scoring import functional_result
from evaluator.common.scoring import score_run, without_time


if TYPE_CHECKING:
    from benchmark.runner.config import RunnerConfig
    from benchmark.runner.container import DeliveryConfig


@dataclass(frozen=True)
class Trial:
    task: str
    repo: Path
    submission: Path
    output: Path
    elapsed: float | None
    limit: int
    hardware: dict
    seeds: tuple[int, ...]
    delivery: RunnerConfig | DeliveryConfig | None = None
    orfs_root: Path | None = None
    t10_compiler_root: Path | None = None
    model: str | None = None
    container: bool = False

    @classmethod
    def from_paths(cls, task, repo, submission, output, elapsed=None, **options):
        suite = yaml.safe_load((repo / "benchmark/manifest.yaml").read_text())
        row = next(t for t in suite["tasks"] if t["id"] == task)
        limit = row["time_limit_minutes"] * 60
        if elapsed is not None and (type(elapsed) not in (int, float)
                                    or not math.isfinite(elapsed) or not 0 <= elapsed <= limit):
            raise ValueError("invalid candidate clock")
        return cls(task, repo, submission, output, elapsed, limit, suite["hardware_limit"],
                   tuple(suite["ppa_measurement"]["layout_seeds"]), **options)

    @classmethod
    def from_config(cls, config, task, run):
        root = config.trial_root
        directory = root / "tasks" / task
        agent = json.loads((directory / "agent_result.json").read_text())
        if agent["task_id"] != task or any(agent[k] != run[k] for k in ("model", "reasoning_effort")):
            raise ValueError("submission identity does not match this trial")
        if agent["elapsed_seconds"] is None:
            raise ValueError("missing candidate clock")
        return cls.from_paths(task, root / "frozen/ic_bcmk", directory / "submission", root / "grading" / task,
                              agent["elapsed_seconds"], delivery=config, model=config.agent.model,
                              orfs_root=config.orfs_root, t10_compiler_root=config.grader.t10_compiler_root)


def replay_delivery(trial: Trial) -> dict:
    from benchmark.runner.adapters import AdapterRuntime, Mount
    from benchmark.runner.config import RunnerConfig
    from benchmark.runner.container import DeliveryConfig, docker_command

    sandbox = trial.output / "delivery_replay"
    sandbox.mkdir()
    for name in ("agent_home", "tmp", "empty_skills", "check"):
        (sandbox / name).mkdir()
    if isinstance(trial.delivery, DeliveryConfig) and trial.task in {"T08", "T09", "T10"}:
        # Build from the selected evaluator, never mount a sibling of arbitrary input.
        from benchmark.runner.public_eda import prepare_public_eda
        with tempfile.TemporaryDirectory(dir=sandbox) as temporary:
            staging = Path(temporary)
            (staging / "workspace").mkdir()
            prepare_public_eda(staging, trial.orfs_root, trial.task)
            (staging / "public_eda").rename(sandbox / "public_eda")
    generated = GENERATED_ROOT_ENTRIES - {"results.json"}
    shutil.copytree(trial.submission, sandbox / "workspace", symlinks=True,
                    ignore=lambda folder, names: generated.intersection(names)
                    if Path(folder) == trial.submission else set())
    for relative in ("common/delivery_check.py", "common/delivery_policy.py", "public_check.py"):
        source = trial.repo / "evaluator" / relative
        shutil.copy2(source, sandbox / "check" / source.name)
    mounts = [Mount(sandbox / "check", "/opt/delivery")]
    kit = trial.submission.parent / "public_eda"
    if isinstance(trial.delivery, RunnerConfig) and kit.is_dir():
        mounts.append(Mount(kit, "/opt/benchmark_eda" if (kit / "task.json").is_file() else "/opt/t08_eda"))
    # The public delivery CLI uses exit 1 for a completed but failed self-check.
    runtime = AdapterRuntime(shlex.join(["python3", "-B", "/opt/delivery/delivery_check.py",
                                         trial.task, "/workspace"]), tuple(mounts))
    name = "ic-bcmk-delivery-" + uuid.uuid4().hex
    cmd = docker_command(trial.delivery, sandbox, runtime, name, offline=True,
                         cpus=trial.hardware["vcpu"], memory_gib=trial.hardware["ram_gib"])
    cmd.insert(2, "--rm")
    try:
        with (trial.output / "delivery_driver.log").open("w") as log:
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=log, text=True, timeout=4000)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        raise
    if result.returncode not in (0, 1):
        result.check_returncode()
    report = json.loads(result.stdout)
    if (report["task_id"] != trial.task or report["delivery_qualified"] is not (result.returncode == 0)
            or tuple(report["delivery_seeds"]) != DEFAULT_DELIVERY_SEEDS or report["replays_per_seed"] != 2):
        raise ValueError("invalid delivery replay result")
    return report


def finish(trial, delivered, scored, status="scored"):
    pending = scored["delivery_penalty_status"] == "pending"
    if trial.elapsed is None and status == "scored_candidate_failure":
        scored = without_time(scored)
    if trial.elapsed is None and status == "scored":
        status = "scored_without_time"
    report = dict(scored, task_id=trial.task, model=trial.model,
                  status="delivery_attribution_pending" if pending else status,
                  elapsed_seconds=trial.elapsed, delivery_attribution_pending=pending,
                  delivery_replay_seeds=delivered["delivery_seeds"])
    atomic_json(trial.output / "report.json", report)
    return report


def grade(trial: Trial, recipe, *, functional_only=False, replay=None) -> dict:
    """Keep unclassified tool failures retryable. Only publish complete outcomes."""
    out = trial.output
    delivered = None
    if not functional_only:
        delivered = (replay or replay_delivery)(trial)
        atomic_json(out / "delivery.json", delivered)
    try:
        source = source_hash(trial.submission)
    except (FileNotFoundError, ValueError):
        if delivered is None:
            raise
        assessment = delivered["delivery_assessment"]
        missing = {"rtl/", "rtl/files.f"}.intersection(assessment["missing_deliverables"])
        invalid = any(e["root_cause"] == "rtl_filelist" and e["attribution"] == "candidate"
                      for e in assessment["errors"])
        if not (missing or invalid):
            raise
        failed = dict(functional_basic=0, functional_edges=0, functional_total=0,
                      full_functional_pass=False, delivery_qualified=False, ppa_eligible=False,
                      ppa_score=0, ppa_rank_bucket=0, time_score=0, rank_key=[0, 0, 0],
                      display_score_before_candidate_penalty=0, score_items=[])
        return finish(trial, delivered, apply_to_score(failed, delivered), "scored_candidate_failure")
    result = recipe.functional(trial)
    atomic_json(out / "functional.json", result)
    if result.get("task_id", result.get("task")) != trial.task or not result.get("groups"):
        raise ValueError("missing or mismatched functional evidence")
    if source_hash(trial.submission) != source:
        raise ValueError("submitted RTL changed during functional acceptance")
    payload = recipe.bind(dict(task_id=trial.task, groups=result["groups"],
                               candidate_source_sha256=source), result)
    if functional_only:
        functional = functional_result(payload)
        atomic_json(out / "functional_score.json", functional)
        report = dict(functional, status="functional_only", candidate_source_sha256=source)
        atomic_json(out / "report.json", report)
        return report
    payload.update(elapsed_seconds=trial.elapsed, time_limit_seconds=trial.limit,
                   delivery_qualified=delivered["delivery_qualified"],
                   delivery_assessment=delivered["delivery_assessment"], power_compile_records=[])
    if trial.elapsed is None:
        payload["timing_source"] = "unavailable"
    scored = score_run(payload)
    atomic_json(out / "functional_score.json", scored)
    if scored["full_functional_pass"] and recipe.qualified(result):
        reference = json.loads((trial.repo / "benchmark/ppa-baselines.json").read_text())["tasks"][trial.task]
        evidence = recipe.measure(trial, reference, source, result)
        payload.update(evidence.score_inputs(trial.task, reference))
        scored = score_run(payload)
        if evidence.measurement is not None and not scored["ppa_eligible"]:
            raise ValueError("official scorer rejected measurement provenance")
        if evidence.confirmed_oom:
            scored["ppa_status"] = "zero_confirmed_40g_oom"
    if source_hash(trial.submission) != source:
        raise ValueError("submitted RTL changed during grading")
    atomic_json(out / "score_input.json", payload)
    return finish(trial, delivered, dict(scored, candidate_source_sha256=source))
