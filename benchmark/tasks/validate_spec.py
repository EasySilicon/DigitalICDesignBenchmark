#!/usr/bin/env python3
"""Check V1 task cards, scoring tables and PPA baselines against the evaluator."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(ROOT.parent))

from evaluator.common import delivery_policy, scoring
from evaluator.physical import budget


V1_MINUTES = [30, 60, 90, 90, 120, 120, 120, 120, 120, 240]


def fail(message: str) -> None:
    raise SystemExit(f"spec validation failed: {message}")


def render_weights(text: str, heading: str, weights: dict[str, str], source: Path) -> str:
    """Fill only the last column of a single table, matching rows by group IDs."""
    lines = text.splitlines(keepends=True)
    headers = [i for i, line in enumerate(lines)
               if line.startswith("| ") and line.rstrip().endswith(f"| {heading} |")]
    if len(headers) != 1:
        fail(f"{source}: expected one {heading} table")
    start = headers[0]
    columns = lines[start].count(" |")
    pending = weights.copy()
    for i in range(start + 2, len(lines)):
        if not lines[i].startswith("|"):
            break
        cells = lines[i].rstrip().split(" |")
        key = cells[0].removeprefix("| ")
        if len(cells) != columns + 1 or cells[-1] or key not in pending:
            fail(f"{source}:{i + 1}: unexpected or duplicate scoring row {key}")
        cells[-2] = " " + pending.pop(key)
        lines[i] = " |".join(cells) + "\n"
    if pending:
        fail(f"{source}: missing scoring rows {list(pending)}")
    return "".join(lines)


def score_tables(rules: dict, *, write: bool = False) -> None:
    tables = {}
    suite = {task: f"{weight * 100:g}%" for task, weight in rules["task_weights"].items()}
    tables[ROOT / "README.md"] = ("显示分权重", suite)
    tables[ROOT / "README.en.md"] = ("Display weight", suite)
    for task, items in rules["tasks"].items():
        directory = ROOT / "tasks" / task
        # T08 publishes its case-fraction rubric directly in normalized points.
        if task == "T08":
            scale = rules["functional_total"] / rules["functional_raw_total"]
            weights = {", ".join(i["groups"]): f'{i["points"] * scale:g}' for i in items}
            headings = {"instruction.md": "Functional points", "instruction.zh-CN.md": "功能分"}
        else:
            weights = {", ".join(i["groups"]): f'{i["layer"]} {i["points"]}' for i in items}
            headings = {"instruction.zh-CN.md": "原始权重", "instruction.md": "Raw weight"}
        if len(weights) != len(items):
            fail(f"{task}: duplicate scoring group combination")
        for name, heading in headings.items():
            tables[directory / name] = (heading, weights)

    changes = {}
    for path, (heading, weights) in tables.items():
        original = path.read_text()
        rendered = render_weights(original, heading, weights, path.relative_to(ROOT))
        if rendered != original:
            changes[path] = rendered
    if changes and not write:
        names = ", ".join(str(p.relative_to(ROOT)) for p in changes)
        fail(f"weights differ from score_rules.json in {names} (see --sync-weights)")
    for path, rendered in changes.items():
        path.write_text(rendered)


def check_tasks(manifest, rules):
    rows = manifest["tasks"]
    if manifest["suite_id"] != "ic-delivery-rtl-v0.3" or manifest["status"] != "design_only":
        fail("unexpected V1 suite ID or release status")
    if manifest["token_usage_policy"] != "record_only":
        fail("token usage must be recorded without a token budget")
    if [row["id"] for row in rows] != sorted(rules["tasks"]):
        fail("task inventory or order differs from the scoring rules")
    if [row["time_limit_minutes"] for row in rows] != V1_MINUTES:
        fail("task time limits differ from the V1 schedule")
    for name in ("README.md", "README.en.md"):
        if not (ROOT / name).read_text().startswith(f"# {manifest['project_name']}\n"):
            fail(f"{name}: project name differs from manifest")
    for index, row in enumerate(rows, 1):
        task = row["id"]
        if row["level_hypothesis"] != index or not row.get("title") or not row.get("origin"):
            fail(f"{task}: inconsistent task metadata")
        if {"same_model_token_cap", "f_points", "p_points"}.intersection(row):
            fail(f"{task}: unexpected token cap or duplicate score weights")
        folder = ROOT / "tasks" / task
        for name in ("instruction.md", "instruction.zh-CN.md"):
            if not (folder / name).read_text().startswith(f"# {task} ·"):
                fail(f"{task}: wrong task ID in {name}")
        if not (folder / "environment/public/tb.sv").is_file():
            fail(f"{task}: missing public testbench")


def check_scores(scores, rules):
    if {"functional_raw_basic_weight", "functional_raw_edge_weight", "task_raw_allocations",
            "task_weights"}.intersection(scores):
        fail("scoring weights belong only in evaluator/common/score_rules.json")
    expected = {
        "functional": rules["functional_total"], "ppa": rules["ppa_points"],
        "completion_time": rules["time_points"], "setup_violation_exponent": rules["setup_violation_exponent"],
        "candidate_delivery_error_penalty": delivery_policy.SINGLE_PENALTY,
        "candidate_delivery_max_penalty": delivery_policy.MAX_PENALTY,
        "delivery_penalty_policy": delivery_policy.POLICY_ID,
        "rank_order": ["functional_total", "ppa_rank_bucket", "completion_time_seconds_ascending"],
        "suite_rank_order": ["full_functional_task_count", "functional_total_sum",
                             "ppa_rank_bucket_sum", "normalized_completion_time_sum_ascending"],
    }
    for key, value in expected.items():
        if scores.get(key) != value:
            fail(f"score.{key} differs from evaluator policy")
    if scores["ppa_rank_resolution_points"] <= 0:
        fail("PPA ranking resolution must be positive")
    score_tables(rules)


def check_baseline(task, row, minimum_annotation):
    # Candidate measurements may have violations. Qualified references must close timing.
    if row.get("qualification_status") != "qualified_1ghz" or not row.get("routed"):
        fail(f"{task}: expected a routed, qualified reference")
    if task == "T10" and row.get("measurement_status") != "three_seed_hybrid":
        fail("T10 requires the V16 whole-cost / PE-internal-timing baseline")
    if not scoring.ppa_provenance_valid(task, row, row):
        fail(f"{task}: incompatible PPA parameters, workload or seed records")
    reports = (("physical_record", "power_record") if task == "T10" else
               ("config", "constraint", "finish_report", "drc_report", "power_report"))
    for record in [row, *row["per_seed"]]:
        aggregate = record is row
        label = task if aggregate else f"{task} seed {record['layout_seed']}"
        for key in (("source", "workload") if aggregate else reports):
            if not re.fullmatch(r"[0-9a-f]{64}", record.get(f"{key}_sha256", "")):
                fail(f"{label}: invalid {key} hash")
        if record["drc_violations"] != 0 or not minimum_annotation <= record["annotation_fraction"] <= 1:
            fail(f"{label}: DRC or power annotation failed")
        for key in ("setup_worst_slack_ns", "hold_worst_slack_ns"):
            if not math.isfinite(record[key]) or record[key] < 0:
                fail(f"{label}: invalid {key}")
        metrics = ("area_um2", "delay_ns", "average_power_mw", "energy_per_op_pj")
        if not aggregate:
            metrics += ("ops",)
        for key in metrics:
            if isinstance(record[key], bool) or not math.isfinite(record[key]) or record[key] <= 0:
                fail(f"{label}: invalid {key}")


def check_ppa(manifest, sources):
    physical = manifest["ppa_measurement"]
    overrides = {"T10": {"physical_runtime_policy": budget.policy_id("T10"),
                         "physical_seed_limit_seconds": budget.limit_seconds("T10"),
                         "ppa_policy": "tasks/T10/environment/ppa-policy-v16.json"}}
    if (physical["physical_runtime_policy"] != budget.POLICY_ID or
            physical["physical_seed_limit_seconds"] != budget.LIMIT_SECONDS or
            physical["task_overrides"] != overrides or
            physical["physical_timeout_scoring"] != "retain_valid_completed_seeds_or_zero"):
        fail("physical deadlines or timeout policy differ from evaluator")
    if any(physical[key] != sources["ppa"][key] for key in ("platform", "flow")):
        fail("PPA platform or flow differs from source lock")
    baselines = json.loads(scoring.BASELINES_PATH.read_text())
    tasks = [row["id"] for row in manifest["tasks"]]
    calibrated = physical["calibrated_baseline_tasks"]
    pending = physical["pending_baseline_tasks"]
    if sorted(calibrated + pending) != sorted(tasks) or set(baselines["tasks"]) != set(calibrated):
        fail("inconsistent calibrated and pending baseline inventory")
    if not calibrated:
        status = ("pending_1ghz_rebaseline", "target_1ghz_pending_physical_calibration", "pending_rebaseline")
    elif pending:
        status = ("partial_1ghz_qualified", "target_1ghz_partially_calibrated", "partial_rebaseline")
    else:
        status = ("qualified_1ghz", "target_1ghz_calibrated", "qualified")
    if (baselines["status"], physical["parameter_set_status"], physical["baseline_values_status"]) != status:
        fail("PPA baseline status differs from calibrated task inventory")
    if baselines["score_bucket_width_points"] != manifest["score"]["ppa_rank_resolution_points"]:
        fail("PPA ranking resolution differs from manifest")
    parameters = baselines["parameter_set"]
    if (physical["layout_seeds"] != list(budget.SEEDS) or physical["shared_clock_period_ps"] != 1000
            or parameters["period_ps"] != physical["shared_clock_period_ps"]):
        fail("inconsistent layout seeds or clock period")
    for task in ("T05", "T08"):
        periods = scoring.expected_ppa_parameters(task)["clock_periods_ps"]
        clocks = {f"{name}_period_ps": period for name, period in periods.items()}
        clocks["relationship"] = "asynchronous"
        if any(data["task_clock_contracts"][task] != clocks for data in (physical, parameters)):
            fail(f"{task}: inconsistent asynchronous clock domains")
    for task in calibrated:
        check_baseline(task, baselines["tasks"][task], physical["minimum_activity_annotation"])


def check_dependencies(sources):
    guide = (ROOT.parent / "env/README.md").read_text()
    ppa, cpu = sources["ppa"], sources["riscv"]
    if ppa["flow_revision"] not in guide or cpu["arch_test_revision"] not in guide:
        fail("environment guide and source lock disagree on ORFS or ACT4 revision")
    for path in (Path(ppa["vendored_platform_path"]) / "config.mk", ppa["vendored_platform_hashes"],
                 cpu["act4_generated_elf_manifest"], "evaluator/tasks/T10/README.md",
                 "evaluator/tasks/T09/cpu_latency_check.py", "evaluator/tasks/T09/timing.py",
                 "evaluator/hidden/T09/t09_timing_tb.sv"):
        if not (ROOT.parent / path).is_file():
            fail(f"missing dependency: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync-weights", action="store_true", help="update only published table weights")
    args = parser.parse_args()
    try:
        rules = scoring.load_rules()
        if args.sync_weights:
            score_tables(rules, write=True)
            return
        manifest = yaml.safe_load((ROOT / "manifest.yaml").read_text())
        sources = yaml.safe_load((ROOT / "sources.lock.yaml").read_text())
        check_tasks(manifest, rules)
        check_scores(manifest["score"], rules)
        check_ppa(manifest, sources)
        check_dependencies(sources)
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        fail(str(exc))
    print(json.dumps({"suite_id": manifest["suite_id"], "tasks": len(manifest["tasks"]),
                      "status": manifest["status"]}))


if __name__ == "__main__":
    main()
