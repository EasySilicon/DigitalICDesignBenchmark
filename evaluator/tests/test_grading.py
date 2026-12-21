"""Exercise frozen and independent grading without a model, Docker or physical tools."""
from contextlib import redirect_stderr
from dataclasses import replace
import io
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from evaluator.common import grading
from evaluator.physical import budget as physical_budget, grading as ppa, power_budget as power_compile_budget
from evaluator.common.delivery_policy import assessment
from evaluator.common.scoring import load_rules
import evaluator.grade as cli
from evaluator.grade import TASKS
from evaluator.public_check import sources_from_filelist
from evaluator.tasks.registry import mac_groups


ROOT = Path(__file__).resolve().parents[2]


def passing(task):
    groups = {group: dict(cases_passed=item.get("required_cases_total", 1),
                          cases_total=item.get("required_cases_total", 1))
              for item in load_rules()["tasks"][task] for group in item["groups"]}
    return dict(task_id=task, groups=groups)


class ReferenceLayoutTest(unittest.TestCase):
    def test_active_references_use_submission_filelists(self):
        references = ROOT / "evaluator/reference"
        self.assertEqual({p.name for p in references.iterdir() if p.is_dir()}, set(TASKS))
        for task in TASKS:
            with self.subTest(task=task):
                self.assertTrue(sources_from_filelist(references / task))

    def test_each_reference_has_one_qualification_bound_to_the_baseline(self):
        evaluator = ROOT / "evaluator"
        self.assertFalse(list(evaluator.glob("*.json")))
        self.assertTrue((evaluator / "common/score_rules.json").is_file())
        baselines = json.loads((ROOT / "benchmark/ppa-baselines.json").read_text())["tasks"]
        for task in TASKS:
            with self.subTest(task=task):
                reference = evaluator / "reference" / task
                self.assertEqual({p.name for p in reference.glob("*.json")}, {"qualification.json"})
                record = json.loads((reference / "qualification.json").read_text())
                self.assertEqual(record["task_id"], task)
                self.assertEqual(record["source_sha256"], baselines[task]["source_sha256"])
                if task <= "T07":
                    # These seven baselines identify the sole RTL file by its content hash.
                    source, = sources_from_filelist(reference)
                    self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), record["source_sha256"])
                    self.assertEqual(record["eligible_mutants"], record["killed_mutants"])
                    self.assertEqual(set(record["reference_groups"]), set(passing(task)["groups"]))

    def test_rtl_power_probes_use_the_qualified_hidden_bench(self):
        for n in range(1, 8):
            task = f"T{n:02d}"
            with self.subTest(task=task):
                trial = SimpleNamespace(repo=ROOT, task=task)
                _, args = ppa.rtl_workload(trial, {"seed": 11})
                bench = args[args.index("--testbench") + 1]
                qualification = json.loads((ROOT / f"evaluator/reference/{task}/qualification.json").read_text())
                self.assertEqual(bench, ROOT / "evaluator" / qualification["hidden_tb_path"])
                ppa.verify_workload(bench, qualification["hidden_tb_sha256"])


class GradingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "frozen").mkdir()
        (root / "frozen/ic_bcmk").symlink_to(ROOT)
        self.config = SimpleNamespace(trial_root=root, agent=SimpleNamespace(model="fixture"),
                                      orfs_root=root / "orfs", grader=SimpleNamespace(t10_compiler_root=None))
        self.delivery = dict(delivery_assessment=assessment(), delivery_qualified=True,
                             delivery_seeds=[11, 29, 47])
        replay = patch.object(grading, "replay_delivery", return_value=self.delivery)
        self.replay = replay.start()
        self.addCleanup(replay.stop)

    def trial(self, task="T02"):
        trial = grading.Trial.from_paths(task, ROOT, self.config.trial_root / "tasks" / task / "submission",
                                        self.config.trial_root / "grading" / task, 60,
                                        orfs_root=self.config.orfs_root, model="fixture")
        trial.output.mkdir(parents=True)
        rtl = trial.submission / "rtl"
        rtl.mkdir(parents=True)
        (rtl / "files.f").write_text("dut.v\n")
        (rtl / "dut.v").write_text("module dut; endmodule\n")
        return trial

    def test_registry_matches_rules_and_stimulus_seeds(self):
        self.assertEqual(set(TASKS), set(load_rules()["tasks"]))
        for index in range(1, 8):
            t = self.trial(f"T{index:02d}")
            with patch("evaluator.tasks.registry.import_module") as module:
                TASKS[t.task].functional(t)
                module.assert_called_once_with(f"evaluator.tasks.{t.task}.check")
                module.return_value.run.assert_called_once_with(t.submission, 20260927 if index == 1 else 20260928)

    def test_independent_functional_only_uses_answer_and_current_judge(self):
        trial = self.trial("T10")
        args = SimpleNamespace(task=trial.task, submission=trial.submission, output=trial.output,
                               functional_only=True, elapsed_seconds=None)
        recipe = replace(TASKS[trial.task], functional=Mock(return_value=passing("T10")), measure=Mock())
        with patch.dict(TASKS, T10=recipe), patch.object(cli, "setup_worker"), patch.object(cli, "inventory", return_value={}):
            result = cli.standalone(args)
            with self.assertRaisesRegex(ValueError, "empty output"):
                cli.standalone(args)
            for unsafe in (trial.submission, trial.submission / "out", ROOT / "out"):
                args.output = unsafe
                with self.assertRaisesRegex(ValueError, "separate"):
                    cli.standalone(args)
        self.replay.assert_not_called()
        recipe.measure.assert_not_called()
        self.assertFalse(result["full_functional_pass"])
        self.assertEqual(result["status"], "functional_only")
        self.assertNotIn("display_score", result)
        self.assertEqual(recipe.functional.call_args.args[0].repo, ROOT)
        self.assertEqual(json.loads((trial.output / "report.json").read_text()), result)

    def test_cli_rejects_mixed_sources_and_incomplete_options(self):
        for options in ("--config x --submission y", "--config x --functional-only",
                        "--submission x", "--submission x --output y --worker",
                        "--submission x --output y --functional-only --elapsed-seconds 5"):
            with self.subTest(options=options), patch("sys.argv", ["grade.py", "--task", "T01", *options.split()]):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    cli.main()
                self.assertEqual(error.exception.code, 2)

    def test_local_environment_reads_only_tools(self):
        trial = self.trial()
        (trial.orfs_root / "flow").mkdir(parents=True)
        (trial.orfs_root / "flow/Makefile").touch()
        env = self.config.trial_root / "env.yaml"
        env.write_text("orfs_root: orfs\ngrader: {command: [unused], lock: host.lock}\n")
        args = SimpleNamespace(environment=env, task=trial.task, orfs_root=None, lock=None, t10_compiler_root=None)
        options, lock = cli.local_environment(args, trial.submission, trial.output)
        self.assertEqual(lock, env.parent / "host.lock")
        self.assertEqual(options["orfs_root"], trial.orfs_root)
        self.assertIsInstance(options["delivery"], cli.DeliveryConfig)
        self.assertFalse(hasattr(options["delivery"], "agent"))
        args.lock = trial.submission / "new"
        with self.assertRaisesRegex(ValueError, "lock"):
            cli.local_environment(args, trial.submission, trial.output)

    def test_real_activity_inputs_match_baseline(self):
        refs = json.loads((ROOT / "benchmark/ppa-baselines.json").read_text())["tasks"]
        for task, prepare, flag in (("T01", ppa.vector_workload, "--vectors"),
                                    ("T09", ppa.cpu_workload, "--elf")):
            _, args = prepare(self.trial(task), refs[task]["workload_parameters"])
            self.assertTrue(args[args.index(flag) + 1].is_file())

    def test_mac_counts_scenarios_once_after_replay(self):
        report = dict(test_groups=[dict(id="frames", cases=[1, 2])],
                      cases={1: dict(passed=True, runs=[{}, {}, {}]), "2": dict(passed=False)})
        self.assertEqual(mac_groups(report), {"frames": dict(cases_passed=1, cases_total=2)})
        del report["cases"][1]
        with self.assertRaises(KeyError):
            mac_groups(report)

    def test_mac_compile_failure_is_not_111_failed_simulations(self):
        trial = self.trial("T08")
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="compiler failed")
        with patch("evaluator.tasks.T08.check.subprocess.run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "attribution required"):
                grading.grade(trial, TASKS["T08"])
        self.assertFalse((trial.output / "report.json").exists())

    def test_t10_totals_alone_cannot_unlock_ppa(self):
        trial = self.trial("T10")
        recipe = replace(TASKS["T10"], functional=Mock(return_value=passing("T10")), measure=Mock())
        report = grading.grade(trial, recipe)
        recipe.measure.assert_not_called()
        self.assertFalse(report["full_functional_pass"])
        self.assertLess(report["functional_total"], 50)
        self.assertFalse(json.loads((trial.output / "score_input.json").read_text())["sustained_throughput_passed"])

    def test_bad_submission_needs_independent_confirmation(self):
        trial = self.trial("T09")
        (trial.submission / "rtl/files.f").unlink()
        recipe = replace(TASKS[trial.task], functional=Mock(), measure=Mock())
        with self.assertRaises(FileNotFoundError):
            grading.grade(trial, recipe)
        self.assertFalse((trial.output / "report.json").exists())
        self.delivery.update(delivery_qualified=False, delivery_assessment=assessment(["rtl/files.f"]))
        report = grading.grade(trial, recipe)
        self.assertEqual(report["status"], "scored_candidate_failure")
        self.assertEqual(report["display_score"], 0)
        self.assertEqual(report["candidate_delivery_penalty"], 5)
        recipe.functional.assert_not_called()
        recipe.measure.assert_not_called()

    def test_incomplete_report_or_tool_failure_keeps_job_retryable(self):
        trial = self.trial()
        for functional in (Mock(return_value=passing("T03")), Mock(return_value={"task_id": "T02"}),
                           Mock(side_effect=RuntimeError("compile failed"))):
            recipe = replace(TASKS[trial.task], functional=functional, measure=Mock())
            with self.assertRaises((RuntimeError, ValueError)):
                grading.grade(trial, recipe)
            self.assertFalse((trial.output / "report.json").exists())
            recipe.measure.assert_not_called()

    def test_pending_delivery_preserves_evidence_without_publishing_points(self):
        trial = self.trial()
        self.delivery.update(delivery_qualified=False, delivery_assessment=assessment(
            errors=[dict(root_cause="self_check", attribution="pending")]))
        source = grading.source_hash(trial.submission)
        records = [physical_budget.receipt(trial.task, source, seed, physical_budget.limit_seconds(trial.task),
                                           "timeout", process_group_terminated=True) for seed in trial.seeds]
        recipe = replace(TASKS[trial.task], functional=Mock(return_value=passing(trial.task)))
        with patch.object(ppa, "_route", side_effect=records) as route, patch.object(ppa, "_power") as power:
            report = grading.grade(trial, recipe)
        self.assertEqual(route.call_count, 3)
        power.assert_not_called()
        self.assertEqual(report["status"], "delivery_attribution_pending")
        self.assertIsNone(report["display_score"])
        self.assertEqual(report["physical_records"], records)

    def test_power_timeout_stops_remaining_seeds_and_requires_source_match(self):
        trial = self.trial()
        source = grading.source_hash(trial.submission)
        record = physical_budget.receipt(trial.task, source, 11, 20, "completed")
        limit = power_compile_budget.limit_seconds(trial.task)
        receipt = dict(policy_id=power_compile_budget.policy_id(trial.task), status="timeout",
                       layout_seed=11, task_id=trial.task, candidate_source_sha256=source,
                       elapsed_seconds=limit, limit_seconds=limit, process_group_terminated=True)
        recipe = replace(TASKS[trial.task], functional=Mock(return_value=passing(trial.task)))
        with patch.object(ppa, "_route", return_value=record) as route, patch.object(ppa, "_power", return_value=receipt):
            report = grading.grade(trial, recipe)
        route.assert_called_once()
        self.assertEqual(report["ppa_status"], power_compile_budget.TIMEOUT_STATUS)
        self.assertEqual(report["display_score"], 50)
        receipt["candidate_source_sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            grading.score_run(dict(json.loads((trial.output / "score_input.json").read_text()),
                                   power_compile_records=[receipt]))

    def test_missing_measurement_cannot_become_zero(self):
        with self.assertRaises(ValueError):
            ppa.Evidence([], []).score_inputs("T01", {})
        with self.assertRaises(ValueError):
            ppa.Evidence([{"status": "completed"}], []).score_inputs("T01", {})

    def test_complete_evidence_uses_actual_scoring_and_separate_delivery_deduction(self):
        trial = self.trial()
        self.delivery.update(delivery_qualified=False, delivery_assessment=assessment(["README.md"]))

        def measure(t, reference, source, result):
            physical = [physical_budget.receipt(t.task, source, seed, 30, "completed") for seed in t.seeds]
            power = [dict(task_id=t.task, candidate_source_sha256=source, layout_seed=seed,
                          policy_id=power_compile_budget.policy_id(t.task), status="completed",
                          elapsed_seconds=5, limit_seconds=power_compile_budget.limit_seconds(t.task))
                     for seed in t.seeds]
            return ppa.Evidence(physical, power, dict(reference, source_sha256=source, routed=True))

        recipe = replace(TASKS[trial.task], functional=Mock(return_value=passing(trial.task)), measure=measure)
        result = grading.grade(trial, recipe)
        self.assertTrue(result["ppa_eligible"])
        self.assertEqual(result["ppa_score"], load_rules()["ppa_reference_points"])
        self.assertEqual(result["candidate_delivery_penalty"], 5)
        self.assertAlmostEqual(result["display_score"], 50 + 35 + 5 * (1 - 60 / trial.limit) - 5)
        payload = json.loads((trial.output / "score_input.json").read_text())
        self.assertEqual(grading.score_run(payload)["display_score"], result["display_score"])
        untimed = replace(trial, elapsed=None, output=trial.output / "untimed")
        untimed.output.mkdir()
        subtotal = grading.grade(untimed, recipe)
        self.assertEqual(subtotal["status"], "scored_without_time")
        self.assertEqual(subtotal["score_without_time"], 80)
        for key in ("display_score", "time_score", "rank_key", "elapsed_seconds"):
            self.assertIsNone(subtotal[key])
        payload = json.loads((untimed.output / "score_input.json").read_text())
        self.assertIsNone(payload["elapsed_seconds"])
        self.assertEqual(grading.score_run(payload)["score_without_time"], 80)
        with self.assertRaises(ValueError):
            grading.score_run(dict(payload, elapsed_seconds=0))

    def test_hybrid_reuses_qualified_structure_and_checks_each_physical_receipt(self):
        t = self.trial("T10")
        source = grading.source_hash(t.submission)
        report = dict(structure=dict(passed=True, pe_module="dut"))
        grading.atomic_json(t.output / "functional.json", report)

        def complete(item, seed, work, orfs, *, container):
            self.assertFalse(container)
            self.assertEqual(item["pe"], "dut")
            receipt = physical_budget.receipt(t.task, source, seed, 12, "completed")
            grading.atomic_json(work / item["model"] / f"seed{seed}/physical_budget.json", receipt)
            return {"exit_code": 0}, {}

        with patch("evaluator.physical.T10.resources.physical", side_effect=complete), patch.object(ppa, "_hybrid_power") as power:
            evidence = ppa.hybrid(t, {}, source, report)
        self.assertEqual([r["layout_seed"] for r in evidence.physical], list(t.seeds))
        power.assert_called_once()
        self.assertEqual(power.call_args.args[1]["source_sha256"], source)

    def test_harbor_hybrid_worker_uses_the_container_budget(self):
        trial = replace(self.trial("T10"), container=True)
        evidence = ppa.Evidence([], [])

        def worker(cmd, **kwargs):
            self.assertNotIn("systemd-run", cmd)
            self.assertEqual(cmd[-2], "--worker")
            request = json.loads(cmd[-1].read_text())
            grading.atomic_json(Path(request["output"]) / "measurement.json", {"measured": True})
            return subprocess.CompletedProcess(cmd, 0)

        with patch("evaluator.physical.T10.resources.container_limits") as limits, \
             patch.object(subprocess, "run", side_effect=worker):
            ppa._hybrid_power(trial, {}, evidence)
        limits.assert_called_once()
        self.assertEqual(evidence.measurement, {"measured": True})

    def test_harbor_hybrid_refuses_incorrect_memory_or_cpu_limits(self):
        from evaluator.physical.T10 import resources
        with patch.object(Path, "read_text", return_value=str(32 * 1024**3)), \
             self.assertRaisesRegex(ValueError, "40 GiB"):
            resources.container_limits()
        with patch.object(Path, "read_text", return_value=str(40 * 1024**3)), \
             patch.object(resources.os, "sched_getaffinity", return_value={0, 1}), \
             patch.object(resources.os, "sched_setaffinity"), self.assertRaisesRegex(ValueError, "four"):
            resources.container_limits()

    def test_hybrid_worker_exit_code_alone_is_not_a_timeout_receipt(self):
        trial = self.trial("T10")
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 124)):
            with self.assertRaisesRegex(ValueError, "compilation evidence"):
                ppa._hybrid_power(trial, {}, ppa.Evidence([], []))

    def test_candidate_clock_and_model_must_belong_to_trial(self):
        trial = self.trial()
        run = dict(model="fixture", reasoning_effort="high")
        for fields in ({"elapsed_seconds": -1}, {"elapsed_seconds": 999999}, {"model": "unrelated"}):
            agent = dict(run, task_id=trial.task, elapsed_seconds=1)
            agent.update(fields)
            grading.atomic_json(trial.submission.parent / "agent_result.json", agent)
            with self.assertRaises(ValueError):
                grading.Trial.from_config(self.config, trial.task, run)
