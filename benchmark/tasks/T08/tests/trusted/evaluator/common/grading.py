"""Harbor grading pipeline. Only the isolated delivery check runs run.sh."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path

import yaml

from evaluator.physical.budget import save as atomic_json
from evaluator.common.delivery_policy import apply_to_score
from evaluator.physical.aggregate import source_hash
from evaluator.common.scoring import score_run, without_time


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


def grade(trial: Trial, recipe, *, replay) -> dict:
    """Keep unclassified tool failures retryable. Only publish complete outcomes."""
    out = trial.output
    delivered = replay(trial)
    atomic_json(out / "delivery.json", delivered)
    try:
        source = source_hash(trial.submission)
    except (FileNotFoundError, ValueError):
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
