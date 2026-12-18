#!/usr/bin/env python3
"""Check the frozen v0.3 task inventory and physical reference contracts."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "evaluator"))
PROJECT_NAME = "Digital IC Design Benchmark for Agents"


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
            headings = ("Functional points", "Functional points")
        else:
            weights = {", ".join(i["groups"]): f'{i["layer"]} {i["points"]}' for i in items}
            headings = ("原始权重", "Raw weight")
        if len(weights) != len(items):
            fail(f"{task}: duplicate scoring group combination")
        for name, heading in zip(("acceptance.md", "README.en.md"), headings):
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


def validate_local() -> tuple[dict, dict]:
    from score_run import load_rules

    manifest = yaml.safe_load((ROOT / "manifest.yaml").read_text())
    if manifest.get("token_usage_policy") != "record_only":
        fail("token usage must be recorded without imposing a token budget")
    physical = manifest.get('ppa_measurement', {})
    if (physical.get('physical_seed_limit_seconds') != 3600 or
            physical.get('physical_runtime_policy') != 'physical-wall-3600s-retain-results-v1' or
            physical.get('task_overrides') != {
                'T10': {
                    'physical_runtime_policy': 'physical-wall-7200s-retain-results-v1',
                    'physical_seed_limit_seconds': 7200,
                    'ppa_policy': 'tasks/T10/ppa-policy-v16.json',
                }
            } or
            physical.get('physical_timeout_scoring') != 'retain_valid_completed_seeds_or_zero'):
        fail('physical evaluation must retain results under the 3600-second default and 7200-second T10 policies')
    sources = yaml.safe_load((ROOT / "sources.lock.yaml").read_text())
    readme = (ROOT / "README.md").read_text()

    if manifest.get("project_name") != PROJECT_NAME:
        fail("project name differs from the canonical name")
    if not readme.startswith(f"# {PROJECT_NAME}\n"):
        fail("benchmark overview title differs from the canonical project name")

    task_rows = manifest["tasks"]
    expected_ids = [f"T{index:02d}" for index in range(1, 11)]
    actual_ids = [row["id"] for row in task_rows]
    if actual_ids != expected_ids:
        fail(f"task IDs/order differ: {actual_ids}")
    expected_task_limits = {
        "T01": 30, "T02": 60, "T03": 90, "T04": 90,
        "T05": 120, "T06": 120, "T07": 120, "T08": 120, "T09": 120, "T10": 240,
    }
    actual_task_limits = {row["id"]: row["time_limit_minutes"] for row in task_rows}
    if actual_task_limits != expected_task_limits:
        fail("task time limits differ from the frozen v0.3 schedule")
    if sum(row["time_limit_minutes"] for row in task_rows) != 1110:
        fail("ten-task time budget must total 18 hours 30 minutes")

    reset_contracts = {
        "T01": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T02": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T03": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T04": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T05": ("`wr_rst_n` 是该域的异步低有效复位", "`rd_rst_n` 是该域的异步低有效复位"),
        "T06": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T07": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T08": ("asynchronous and active high", "without waiting for a clock edge"),
        "T09": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        "T10": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
    }

    rules = load_rules()
    score_tables(rules)
    scores = manifest["score"]
    if {"functional_raw_basic_weight", "functional_raw_edge_weight", "task_raw_allocations",
            "task_weights"}.intersection(scores):
        fail("scoring weights belong only in evaluator/score_rules.json")
    if sum(scores[key] for key in ("functional", "ppa", "completion_time")) != 125:
        fail("suite display score does not sum to 125")
    if (scores["functional"], scores["ppa"], scores["completion_time"]) != (
            rules["functional_total"], rules["ppa_points"], rules["time_points"]):
        fail("display score allocation differs from score_rules.json")
    if scores.get("candidate_delivery_error_penalty") != 5:
        fail("a single delivery-contract violation must deduct 5 display points")
    if scores.get("candidate_delivery_max_penalty") != 10 or \
            scores.get("delivery_penalty_policy") != "delivery-contract-cap10-v1":
        fail("delivery-contract deductions must use the current policy and a 10-point cap")
    if scores.get("setup_violation_exponent") != 4:
        fail("setup violations must use the frozen fourth-power frequency penalty")
    if scores["rank_order"] != ["functional_total", "ppa_rank_bucket", "completion_time_seconds_ascending"]:
        fail("rank priority differs from function → PPA → time")
    if scores["suite_rank_order"] != ["full_functional_task_count", "functional_total_sum",
                                      "ppa_rank_bucket_sum", "normalized_completion_time_sum_ascending"]:
        fail("suite rank priority differs from function → PPA → time")
    if scores["ppa_rank_resolution_points"] <= 0:
        fail("PPA ranking resolution must be positive")
    if manifest["ppa_measurement"]["platform"] != sources["ppa"]["platform"]:
        fail("PPA platform differs between manifest and source lock")
    if manifest["ppa_measurement"]["flow"] != sources["ppa"]["flow"]:
        fail("PPA flow differs between manifest and source lock")
    baselines = json.loads((ROOT / "ppa-baselines.json").read_text())
    ppa_inventory = manifest["ppa_measurement"]
    calibrated = ppa_inventory["calibrated_baseline_tasks"]
    pending = ppa_inventory["pending_baseline_tasks"]
    if len(calibrated) != len(set(calibrated)) or len(pending) != len(set(pending)) or \
            set(calibrated).intersection(pending) or \
            set(calibrated).union(pending) != set(expected_ids) or \
            set(baselines["tasks"]) != set(calibrated):
        fail("PPA baseline scope must identify calibrated and pending tasks")
    expected_baseline_status = ("pending_1ghz_rebaseline" if not calibrated else
                                "qualified_1ghz" if not pending else
                                "partial_1ghz_qualified")
    if baselines["status"] != expected_baseline_status:
        fail("1 GHz PPA baseline status differs from calibrated task inventory")
    if baselines["score_bucket_width_points"] != scores["ppa_rank_resolution_points"]:
        fail("PPA baseline bucket width differs from manifest")
    t05_clocks = ppa_inventory.get("task_clock_contracts", {}).get("T05")
    t05_expected = {"wr_clk_period_ps": 1000, "rd_clk_period_ps": 1000,
                    "relationship": "asynchronous"}
    expected_parameter_status = ("target_1ghz_pending_physical_calibration"
                                 if not calibrated else
                                 "target_1ghz_calibrated" if not pending else
                                 "target_1ghz_partially_calibrated")
    expected_values_status = ("pending_rebaseline" if not calibrated else
                              "qualified" if not pending else "partial_rebaseline")
    if ppa_inventory["shared_clock_period_ps"] != 1000 or \
            t05_clocks != t05_expected or \
            baselines["parameter_set"].get("task_clock_contracts", {}).get("T05") != t05_expected or \
            ppa_inventory["parameter_set_status"] != expected_parameter_status or \
            ppa_inventory["baseline_values_status"] != expected_values_status or \
            baselines["parameter_set"]["period_ps"] != 1000:
        fail("1 GHz target differs from baseline records")
    common_parameters = {"platform": "ASAP7_7p5t_RVT_NLDM", "period_ps": 1000,
                         "corner": "WC", "utilization": 10, "density": 0.6,
                         "seeds": [11, 29, 47]}
    for task_id in calibrated:
        row = baselines["tasks"][task_id]
        parameters = dict(common_parameters)
        if task_id == "T05":
            parameters.update({"clock_periods_ps": {"wr_clk": 1000, "rd_clk": 1000},
                               "asynchronous_clock_groups": [["wr_clk", "rd_clk"]]})
        if task_id == "T08":
            from t11_sram import contract
            parameters.update(corner="mixed_WC_standard_cells_TT_SRAM",
                              clock_periods_ps={clock:1000 for clock in ("logic_clk","tx_clk","rx_clk")},
                              asynchronous_clock_groups=[["logic_clk","tx_clk","rx_clk"]],
                              ppa_policy_revision="2.0-lambdapdk-tdp-1ghz",
                              memory_mapping="lambdapdk_tdp_4096x32",sram_contract=contract(),
                              drc_scope=contract()["drc_scope"],lvs_performed=False)
        seed_hash_keys = ("config_sha256", "constraint_sha256", "finish_report_sha256",
                          "drc_report_sha256", "power_report_sha256")
        measurement_status = "three_seed"
        if task_id == "T10":
            from score_run import expected_ppa_parameters, ppa_provenance_valid
            parameters = expected_ppa_parameters("T10")
            measurement_status = "three_seed_hybrid"
            seed_hash_keys = ("physical_record_sha256", "power_record_sha256")
            if not ppa_provenance_valid("T10", row, row):
                fail("T10 requires the qualified v16 whole-cost / PE-internal-timing baseline")
        seeds = row.get("per_seed")
        hashes = (row.get("source_sha256", ""), row.get("workload_sha256", ""))
        if row.get("task_id") != task_id or \
                row.get("qualification_status") != "qualified_1ghz" or \
                row.get("measurement_status") != measurement_status or \
                row.get("parameter_set") != parameters or \
                not row.get("routed") or row.get("drc_violations") != 0 or \
                row.get("setup_worst_slack_ns", -1) < 0 or \
                row.get("hold_worst_slack_ns", -1) < 0 or \
                row.get("annotation_fraction", 0) < ppa_inventory["minimum_activity_annotation"] or \
                any(len(value) != 64 or any(character not in "0123456789abcdef" for character in value)
                    for value in hashes) or \
                any(not isinstance(row.get(key), (int, float)) or row[key] <= 0
                    for key in ("area_um2", "delay_ns", "average_power_mw",
                                "energy_per_op_pj")) or \
                not isinstance(seeds, list) or len(seeds) != 3 or \
                any(not isinstance(seed, dict) for seed in seeds) or \
                sorted(seed.get("layout_seed") for seed in seeds
                       if isinstance(seed, dict)) != [11, 29, 47] or \
                any(seed.get("drc_violations") != 0 or
                    seed.get("setup_worst_slack_ns", -1) < 0 or
                    seed.get("hold_worst_slack_ns", -1) < 0 or
                    seed.get("annotation_fraction", 0) < ppa_inventory["minimum_activity_annotation"] or
                    any(not isinstance(seed.get(key), (int, float)) or seed[key] <= 0
                        for key in ("area_um2", "delay_ns", "average_power_mw",
                                    "energy_per_op_pj", "ops")) or
                    any(len(seed.get(key, "")) != 64 or
                        any(character not in "0123456789abcdef" for character in seed.get(key, ""))
                        for key in seed_hash_keys)
                    for seed in seeds):
            fail(f"invalid qualified PPA baseline: {task_id}")
    for index, row in enumerate(task_rows, start=1):
        task_id = row["id"]
        task_dir = ROOT / "tasks" / task_id
        task_doc = task_dir / "task.md"
        acceptance_doc = task_dir / "acceptance.md"
        task_metadata = yaml.safe_load((task_dir / "task.yaml").read_text())
        if not task_doc.is_file() or not task_doc.read_text().startswith(f"# {task_id} ·"):
            fail(f"missing task-local task card: {task_id}")
        task_text = task_doc.read_text()
        if any(phrase not in task_text for phrase in reset_contracts[task_id]):
            fail(f"task card does not state its reset contract explicitly: {task_id}")
        if not acceptance_doc.is_file() or not acceptance_doc.read_text().startswith(f"# {task_id}"):
            fail(f"missing task-local acceptance plan: {task_id}")
        if f"| {task_id} |" not in readme:
            fail(f"missing overview row: {task_id}")
        fields = ("id", "title", "level_hypothesis", "origin", "time_limit_minutes")
        if not isinstance(task_metadata, dict) or set(task_metadata) != set(fields):
            fail(f"{task_id}: task.yaml must contain only {fields}")
        for key in fields:
            if task_metadata.get(key) != row[key]:
                fail(f"task metadata differs from manifest: {task_id}/{key}")
        if any(key in row or key in task_metadata for key in ("f_points", "p_points")):
            fail(f"{task_id}: item weights belong only in evaluator/score_rules.json")
        if row["level_hypothesis"] != index:
            fail(f"level hypothesis/order differs: {task_id}")
        if "same_model_token_cap" in row or "same_model_token_cap" in task_metadata:
            fail(f"token budgets are not part of the benchmark: {task_id}")
        if row["time_limit_minutes"] <= 0:
            fail(f"invalid resource budget: {task_id}")

    if manifest["status"] != "design_only":
        fail("status cannot advance without the publication gates")
    for required in ("README.md", "README.en.md", "npu-validation.md"):
        if not (ROOT / required).is_file():
            fail(f"missing required document: {required}")
    for heading in ("## 共享任务规则", "## 通用验收规则", "## 验证与交付契约",
                    "## 评测与评分方法", "## PPA 测量与评分", "## 领域与难度覆盖"):
        if heading not in readme:
            fail(f"missing benchmark README section: {heading}")
    env_guide = ROOT.parent / "env" / "README.md"
    if not env_guide.is_file():
        fail("missing environment installation guide")
    guide_text = env_guide.read_text()
    if sources["ppa"]["flow_revision"] not in guide_text:
        fail("environment guide ORFS revision differs from source lock")
    if sources["riscv"]["arch_test_revision"] not in guide_text:
        fail("environment guide ACT4 revision differs from source lock")
    vendored_platform = ROOT.parent / sources["ppa"]["vendored_platform_path"]
    if not (vendored_platform / "config.mk").is_file():
        fail("vendored ASAP7 platform is missing")
    if not (ROOT.parent / sources["ppa"]["vendored_platform_hashes"]).is_file():
        fail("vendored ASAP7 hash manifest is missing")
    for task_id in expected_ids:
        if not (ROOT / "tasks" / task_id / "public/tb.sv").is_file():
            fail(f"missing executable public testbench: {task_id}")
    if not (ROOT.parent / sources["riscv"]["act4_generated_elf_manifest"]).is_file():
        fail("missing generated ACT4 ELF inventory")
    cpu_plan = (ROOT / "tasks" / "T09" / "acceptance.md").read_text()
    if "CPU-PIPE-LAT" not in cpu_plan or "CPU-PIPE-THRU" in cpu_plan:
        fail("CPU structural timing gate must use per-instruction latency")
    if not (ROOT.parent / "evaluator" / "cpu_latency_check.py").is_file():
        fail("missing CPU latency trace checker")
    for name in ("t09_timing_check.py", "t09_timing_tb.sv"):
        if not (ROOT.parent / "evaluator" / name).is_file():
            fail(f"missing CPU cycle-performance checker: {name}")
    if "port_timing_v1" not in cpu_plan or "N + M×(response_cycles+ready_delay) + H" not in cpu_plan:
        fail("CPU cycle policy is missing its explicit workload budget")
    report_schema = json.loads((ROOT / "report.schema.json").read_text())
    if report_schema["properties"]["suite_id"]["const"] != manifest["suite_id"]:
        fail("report schema suite ID differs from manifest")
    if report_schema["properties"]["ppa_platform"]["const"] != sources["ppa"]["platform"]:
        fail("report schema PPA platform differs from source lock")
    if report_schema["properties"]["ppa_flow"]["const"] != sources["ppa"]["flow"]:
        fail("report schema PPA flow differs from source lock")
    if __package__:
        from .freeze_tasks import verify
    else:
        from freeze_tasks import verify
    try:
        for task_id in ("T08", "T09"):
            verify(task_id)
    except (OSError, ValueError, KeyError) as exc:
        fail(str(exc))
    return manifest, sources


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sync-weights", action="store_true",
                        help="update only published table weights from evaluator/score_rules.json")
    if parser.parse_args().sync_weights:
        from score_run import load_rules
        score_tables(load_rules(), write=True)
        return
    manifest, sources = validate_local()
    print(json.dumps({"suite_id": manifest["suite_id"], "tasks": len(manifest["tasks"]),
                      "status": manifest["status"]}))


if __name__ == "__main__":
    main()
