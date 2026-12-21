import json
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from benchmark.runner.config import load_config
from benchmark.runner.adapters import AdapterRuntime, AuditResult
from benchmark.runner.orchestrator import SuiteRunner, disk_limit_bytes
from benchmark.runner.pipeline import PipelineError
from benchmark.tests.test_runner_config import valid_config


class RunnerOrchestratorTest(unittest.TestCase):
    def test_builtin_grader_uses_snapshot_and_explicit_command_overrides_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            path = root / "runner.yaml"
            command = value["grader"].pop("command")
            path.write_text(yaml.safe_dump(value))
            runner = SuiteRunner(load_config(path))
            self.assertEqual(runner._grader_command({"id": "T01"}, root, root),
                             [sys.executable, "-B", str(runner.frozen / "evaluator/grade.py"),
                              "--config", str(path), "--task", "T01", "--worker"])
            (root / "agent_result.json").write_text('{"elapsed_seconds": 55}')
            value["grader"]["command"] = command
            path.write_text(yaml.safe_dump(value))
            runner = SuiteRunner(load_config(path))
            self.assertEqual(runner._grader_command({"id": "T01"}, root, root), ["python3", "grade.py", "T01"])

    def test_resuming_an_implicit_language_keeps_the_frozen_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            repo = Path(value["repo_root"])
            source = Path(__file__).resolve().parents[1]
            for name in ("evaluator", "env", "vendor", "benchmark"):
                (repo / name).mkdir()
            (repo / "benchmark/runner").mkdir()
            for name in ("manifest.yaml", "runner/prepare_trial.py", "candidate-rules.md"):
                shutil.copy2(source / name, repo / "benchmark" / name)
            for task in value["task_order"]:
                shutil.copytree(source / "tasks" / task, repo / "benchmark/tasks" / task)
            shutil.copy2(source.parent / "evaluator/public_check.py", repo / "evaluator")
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(value))
            config = load_config(config_path)
            # Simulate a trial created when the implicit language was "original".
            first = SuiteRunner(replace(config, task_language="original"))
            first.initialize()
            resumed = SuiteRunner(config)
            resumed.initialize()
            task, _ = resumed._prepare_task(resumed.tasks[1])
            spec = task / "workspace/benchmark/tasks/T02/task.md"
            self.assertEqual(spec.read_bytes(), (source / "tasks/T02/instruction.zh-CN.md").read_bytes())

    def test_disk_limit_units_and_old_snapshots(self):
        self.assertEqual(disk_limit_bytes({"disk_gb": 20}), 20_000_000_000)
        self.assertEqual(disk_limit_bytes({"disk_gib": 100}), 100 * 2**30)
        for value in ({}, {"disk_gb": 0}, {"disk_gb": True}, {"disk_gib": -1},
                      {"disk_gb": 20, "disk_gib": 100}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                disk_limit_bytes(value)

    def test_candidate_disk_boundary_and_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "runner.yaml"
            config.write_text(yaml.safe_dump(valid_config(root)))
            runner = SuiteRunner(load_config(config))
            runner.manifest = yaml.safe_load((Path(__file__).resolve().parents[1] / "manifest.yaml").read_text())
            task = runner.root / "tasks/T01"
            private = runner.config.private_root / runner.root.name / "T01"
            for path in (task / "workspace", task / "agent_home", task / "tmp", private):
                path.mkdir(parents=True)
                (path / "data").write_bytes(b"x")
            (task / "session.jsonl").write_text("host log")
            self.assertEqual(runner._check_disk(task), 4)
            (task / "run_manifest.json").write_text('{"container":"fake"}')
            (task / "workspace/TRIAL_CLOCK.json").write_text('{"deadline_epoch":0}')
            with patch("benchmark.runner.orchestrator.disk_usage",
                       side_effect=[20_000_000_000, 0, 0, 0]):
                self.assertEqual(runner._check_disk(task), 20_000_000_000)
            for running in (True, False):
                runner._container_state = Mock(return_value={"Running": running})
                with self.subTest(running=running), patch("benchmark.runner.orchestrator.disk_usage",
                        side_effect=[20_000_000_000, 0, 0, 1]), patch(
                        "benchmark.runner.orchestrator.subprocess.run") as docker:
                    with self.assertRaisesRegex(RuntimeError, "exceeded the benchmark disk limit"):
                        runner._recover_agent({"id": "T01"}, task, AdapterRuntime(""))
                    if running:
                        docker.assert_called_once_with(["docker", "stop", "--time", "10", "fake"],
                                                       capture_output=True)
                    else:
                        docker.assert_not_called()

    def test_summary_uses_frozen_weights_even_after_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "runner.yaml"
            config.write_text(yaml.safe_dump(valid_config(root)))
            runner = SuiteRunner(load_config(config))
            evaluator = runner.frozen / "evaluator"
            evaluator.mkdir(parents=True)
            source = Path(__file__).resolve().parents[2] / "evaluator"
            (evaluator / "common").mkdir()
            shutil.copy2(source / "common/scoring.py", evaluator / "common")
            rules = json.loads((source / "common/score_rules.json").read_text())
            weights = rules["task_weights"]
            weights["T01"], weights["T09"] = weights["T09"], weights["T01"]
            path = evaluator / "common/score_rules.json"
            path.write_text(json.dumps(rules))
            output = runner.root / "grading/T01"
            output.mkdir(parents=True)
            (output / "report.json").write_text(
                '{"task_id":"T01","status":"scored","display_score":50}')

            for instance in (runner, SuiteRunner(load_config(config))):
                instance.tasks = ({"id": "T01"},)
                self.assertEqual(instance._summary()["weighted_contributions"],
                                 {"T01": 50 * weights["T01"]})
            weights["T01"] = 0
            path.write_text(json.dumps(rules))
            with self.assertRaisesRegex(ValueError, "task weights"):
                SuiteRunner(load_config(config))._summary()

    def test_bad_score_does_not_discard_other_contributions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "runner.yaml"
            config.write_text(yaml.safe_dump(valid_config(root)))
            runner = SuiteRunner(load_config(config))
            runner.frozen = Path(__file__).resolve().parents[2]
            runner.tasks = ({"id": "T01"}, {"id": "T02"})
            for task, score in (("T01", 126), ("T02", 0)):
                output = runner.root / "grading" / task
                output.mkdir(parents=True)
                (output / "report.json").write_text(json.dumps(
                    {"task_id": task, "status": "scored", "display_score": score}))
            summary = runner._summary()
            self.assertEqual(summary["graded_tasks"], 1)
            self.assertEqual(summary["weighted_contributions"], {"T02": 0})
            self.assertEqual(summary["tasks"][0]["status"], "invalid_score")
            self.assertIsNone(summary["tasks"][0]["display_score"])

    def test_cpu_scheduling_policy_reaches_host_grade_request(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value['grader']['cpu_weight'] = 10000
            config_path = root/'runner.yaml'
            config_path.write_text(yaml.safe_dump(value))
            runner = SuiteRunner(load_config(config_path))
            directory = runner.root/'tasks/T01'
            directory.mkdir(parents=True)
            (directory/'agent_result.json').write_text('{"elapsed_seconds":1}')
            runner._grader_command = Mock(return_value=['fake-grader','T01'])
            runner.event = Mock()
            runner._summary = Mock()
            def fake_job(*args, **kwargs):
                output = runner.root/'grading/T01'
                (output/'report.json').write_text('{"task_id":"T01","status":"scored","display_score":50}')
                scope = {"cgroup": "/grader", "cpu_weight": 10000}
                (output/'resource_usage.json').write_text(json.dumps({
                    "status": "completed", "returncode": 0, "requested_cpu_weight": 10000,
                    "before": scope, "after": scope,
                }))
                process = Mock()
                process.poll.return_value = 0
                process.wait.return_value = 0
                return process
            with patch('benchmark.runner.orchestrator.subprocess.Popen', side_effect=fake_job):
                runner.grade({'id':'T01'}, directory)
            request = json.loads((runner.root/'grading/T01/grade_job.json').read_text())
            self.assertEqual(request['cpu_weight'],10000)
            self.assertEqual(request['command'],['fake-grader','T01'])
            self.assertNotIn('cpu_weight',runner.config.agent.options)

    def test_grading_continues_and_resume_retries_only_the_failed_job(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "runner.yaml"
            config.write_text(yaml.safe_dump(valid_config(root)))
            runner = SuiteRunner(load_config(config))
            runner.initialize = Mock()
            runner.preflight = Mock()
            runner.frozen = Path(__file__).resolve().parents[2]
            runner.tasks = tuple({"id": task_id} for task_id in ("T08", "T09", "T10"))
            for task in runner.tasks:
                directory = runner.root / "tasks" / task["id"]
                directory.mkdir(parents=True)
                (directory / "agent_result.json").write_text('{"elapsed_seconds": 1}')
            runner.develop = Mock(side_effect=lambda task: runner.root / "tasks" / task["id"])
            event = Mock(wraps=runner.event)
            runner.event = event
            grader = root / "grader.py"
            grader.write_text('''
import json
from pathlib import Path
import sys

task_id = sys.argv[1]
output = Path(sys.argv[2])
with (output.parent / "invocations.txt").open("a") as log:
    log.write(task_id + "\\n")
status = "scored"
if task_id == "T08":
    status = "delivery_attribution_pending"
elif task_id == "T09" and not (output.parent / "allow-t09").exists():
    status = "infrastructure_pending"
(output / "report.json").write_text(json.dumps({
    "task_id": task_id, "status": status, "display_score": 70,
}))
''')
            runner._grader_command = Mock(side_effect=lambda task, _, output: [
                sys.executable, str(grader), task["id"], str(output),
            ])

            with self.assertRaisesRegex(PipelineError, "T09.*retryable_report"):
                runner.run()
            grading = runner.root / "grading"
            invocations = grading / "invocations.txt"
            summary_path = runner.root / "summary.json"
            original = (grading / "T08/report.json").read_bytes()
            self.assertEqual(invocations.read_text().splitlines(), ["T08", "T09", "T10"])
            summary = json.loads(summary_path.read_text())
            self.assertEqual(summary["graded_tasks"], 1)
            self.assertEqual(set(summary["weighted_contributions"]), {"T10"})
            self.assertEqual([row["status"] for row in summary["tasks"]],
                             ["delivery_attribution_pending", "retryable_report", "scored"])

            (grading / "allow-t09").touch()
            runner.run()
            self.assertEqual(invocations.read_text().splitlines(), ["T08", "T09", "T10", "T09"])
            self.assertEqual((grading / "T08/report.json").read_bytes(), original)
            self.assertEqual(json.loads(summary_path.read_text())["graded_tasks"], 2)
            self.assertEqual(event.call_args.args, ("SUITE_GRADING_PENDING",))

            (grading / "T08/report.json").write_text(
                '{"task_id":"T08","status":"scored","display_score":65}')
            runner.run()
            self.assertEqual(invocations.read_text().splitlines(), ["T08", "T09", "T10", "T09"])
            self.assertEqual(json.loads(summary_path.read_text())["graded_tasks"], 3)
            self.assertEqual(event.call_args.args, ("SUITE_COMPLETE",))

    def test_frozen_legacy_wrapper_must_have_verified_delivery_pending_phase(self):
        for phase in ("retryable_report", "grader_failed"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                config = root / "runner.yaml"
                config.write_text(yaml.safe_dump(valid_config(root)))
                runner = SuiteRunner(load_config(config))
                runner.frozen = Path(__file__).resolve().parents[2]
                runner._grader_command = Mock(return_value=["grader", "T08"])

                def fake_job(*args, **kwargs):
                    output = runner.root / "grading/T08"
                    (output / "report.json").write_text(
                        '{"task_id":"T08","status":"delivery_attribution_pending"}')
                    (output / "job_status.json").write_text(json.dumps({"phase": phase}))
                    process = Mock()
                    process.poll.return_value = process.wait.return_value = 75
                    return process

                with patch("benchmark.runner.orchestrator.subprocess.Popen", side_effect=fake_job):
                    task = {"id": "T08"}
                    submission = runner.root / "tasks/T08"
                    if phase == "retryable_report":
                        self.assertEqual(runner.grade(task, submission)["status"],
                                         "delivery_attribution_pending")
                    else:
                        with self.assertRaisesRegex(RuntimeError, "grader_failed"):
                            runner.grade(task, submission)

    def test_successful_cli_delivery_after_child_oom_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(value))
            runner = SuiteRunner(load_config(config_path))
            runner.config = replace(runner.config,
                                    agent=replace(runner.config.agent, adapter="claude"))
            directory = runner.root / "tasks/T01"
            (directory / "workspace").mkdir(parents=True)
            (directory / "workspace/delivery.txt").write_text("original delivery")
            (directory / "session.jsonl").write_text(json.dumps(
                dict(type="result", subtype="success", is_error=False)) + "\n")
            runner.adapter = Mock()
            runner.adapter.audit.return_value = AuditResult(True, False, "session", 123, True, True)
            runner.event = Mock()
            runner._summary = Mock()
            state = dict(OOMKilled=True, ExitCode=0)
            runner._finalize_agent(dict(id="T01", time_limit_minutes=3), directory,
                                   AdapterRuntime(""), state, 42)
            record = json.loads((directory / "agent_result.json").read_text())
            self.assertTrue(record["completed_after_child_oom"])
            self.assertTrue(record["container_oom_observed"])
            self.assertEqual(record["elapsed_seconds"], 42)
            self.assertEqual(json.loads((directory / "container_exit.json").read_text()), state)
            self.assertEqual((directory / "submission/delivery.txt").read_text(), "original delivery")

    def test_oom_without_successful_cli_delivery_still_stops_recovery(self):
        for code, success in ((137, True), (0, False)):
            with self.subTest(code=code, success=success), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                value = valid_config(root)
                config_path = root / "runner.yaml"
                config_path.write_text(yaml.safe_dump(value))
                runner = SuiteRunner(load_config(config_path))
                runner.config = replace(runner.config,
                                        agent=replace(runner.config.agent, adapter="claude"))
                directory = runner.root / "tasks/T01"
                directory.mkdir(parents=True)
                (directory / "session.jsonl").write_text(json.dumps(dict(
                    type="result", subtype="success" if success else "error",
                    is_error=not success)) + "\n")
                runner.adapter = Mock()
                runner.adapter.audit.return_value = AuditResult(True, False, "session", 123, True)
                with self.assertRaisesRegex(RuntimeError, "RAM limit"):
                    runner._finalize_agent(dict(id="T01", time_limit_minutes=3), directory,
                                           AdapterRuntime(""), dict(OOMKilled=True, ExitCode=code), 42)
                self.assertFalse((directory / "agent_result.json").exists())

    def test_only_kill_at_configured_timeout_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(valid_config(root)))
            runner = SuiteRunner(load_config(config_path))
            directory = runner.root / "tasks/T02"
            (directory / "workspace").mkdir(parents=True)
            (directory / "workspace/delivery.txt").write_text("original delivery")
            (directory / "workspace/results.json").write_text('{"passed": true}')
            (directory / "workspace/build").mkdir()
            (directory / "workspace/build/simulator").touch()
            (directory / "workspace/rtl/build").mkdir(parents=True)
            (directory / "workspace/rtl/build/fifo.sv").touch()
            runner.adapter = Mock()
            runner.adapter.audit.return_value = AuditResult(True, True, "session", 123, True)
            runner.event = Mock()
            runner._summary = Mock()
            task = {"id": "T02", "time_limit_minutes": 60}
            runtime = AdapterRuntime("exec timeout --signal=INT --kill-after=15s 3600s agent")
            state = {"ExitCode": 137, "OOMKilled": False}

            for elapsed, command in ((3599, runtime), (3650, runtime), (3615, AdapterRuntime("agent"))):
                with self.subTest(elapsed=elapsed, command=command):
                    with self.assertRaises(RuntimeError):
                        runner._finalize_agent(task, directory, command, state, elapsed)
            with self.assertRaisesRegex(RuntimeError, "RAM limit"):
                runner._finalize_agent(task, directory, runtime, dict(state, OOMKilled=True), 3615)
            self.assertFalse((directory / "submission").exists())

            runner._finalize_agent(task, directory, runtime, state, 3615.18, recovered=True)
            record = json.loads((directory / "agent_result.json").read_text())
            self.assertEqual(record["exit_code"], 137)
            self.assertEqual(record["elapsed_seconds"], 3600)
            self.assertEqual(record["stop_reason"], "development_time_limit")
            self.assertTrue(record["recovered_completed_attempt"])
            self.assertEqual((directory / "submission/delivery.txt").read_text(), "original delivery")
            self.assertTrue((directory / "submission/results.json").is_file())
            self.assertFalse((directory / "submission/build").exists())
            self.assertTrue((directory / "workspace/build/simulator").is_file())
            self.assertTrue((directory / "submission/rtl/build/fifo.sv").is_file())

    def test_codex_completed_turn_after_child_oom_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value['agent']['adapter'] = 'codex'
            config_path = root / 'runner.yaml'
            config_path.write_text(yaml.safe_dump(value))
            runner = SuiteRunner(load_config(config_path))
            directory = runner.root / 'tasks/T01'
            (directory / 'workspace').mkdir(parents=True)
            (directory / 'workspace/delivery.txt').write_text('original delivery')
            (directory / 'session.jsonl').write_text('\n'.join(map(json.dumps, [
                {'type': 'thread.started', 'thread_id': 'session'},
                {'type': 'turn.started'}, {'type': 'turn.completed', 'usage': {}},
            ])) + '\n')
            runner.event = Mock()
            runner._summary = Mock()
            runner._finalize_agent({'id': 'T01', 'time_limit_minutes': 3}, directory,
                                   AdapterRuntime(''), {'OOMKilled': True, 'ExitCode': 0}, 42)
            record = json.loads((directory / 'agent_result.json').read_text())
            self.assertTrue(record['completed_after_child_oom'])
            self.assertTrue(record['container_oom_observed'])


    def test_pending_user_confirmation_blocks_model_start(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(value, sort_keys=False))
            runner = SuiteRunner(load_config(config_path))
            runner.root.mkdir()
            (runner.root / "AWAITING_USER_CONFIRMATION").touch()
            with self.assertRaisesRegex(RuntimeError, "awaiting explicit user confirmation"):
                runner.run()
            self.assertFalse((runner.root / "run_manifest.json").exists())

    def test_initialization_freezes_inputs_and_reads_limits_only_from_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value["task_order"] = ["T01"]
            repo = Path(value["repo_root"])
            for name in ("benchmark", "evaluator", "env", "vendor"):
                (repo / name).mkdir(parents=True, exist_ok=True)
                (repo / name / "marker.txt").write_text(name)
            (repo / "benchmark/manifest.yaml").write_text(yaml.safe_dump({
                "suite_id": "test-suite", "token_usage_policy": "record_only",
                "hardware_limit": {"vcpu": 7, "ram_gib": 13, "disk_gib": 17},
                "tasks": [{"id": "T01", "time_limit_minutes": 3}],
            }, sort_keys=False))
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(value, sort_keys=False))
            runner = SuiteRunner(load_config(config_path))
            runner.initialize()
            runner.preflight()
            manifest = json.loads((Path(value["trial_root"]) / "run_manifest.json").read_text())
            self.assertEqual(manifest["hardware_limit"],
                             {"vcpu": 7, "ram_gib": 13, "disk_gib": 17})
            self.assertEqual(manifest["token_usage_policy"], "record_only")
            self.assertFalse(manifest["token_stop_enabled"])
            self.assertTrue((Path(value["trial_root"]) /
                             "frozen/ic_bcmk/benchmark/manifest.yaml").is_file())

    def test_first_preflight_can_be_corrected_before_configuration_is_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            value = valid_config(base)
            repo = Path(value["repo_root"])
            for name in ("benchmark", "evaluator", "env", "vendor"):
                (repo / name).mkdir()
            src = Path(__file__).resolve().parents[1]
            shutil.copy2(src / "manifest.yaml", repo / "benchmark")
            cfg = base / "test.yaml"
            binary = value["agent"]["binary"]
            value["agent"]["binary"] = str(base / "missing")
            cfg.write_text(yaml.safe_dump(value))
            runner = SuiteRunner(load_config(cfg))
            (repo / "vendor").rmdir()
            with self.assertRaisesRegex(ValueError, "snapshot source is missing"):
                runner.main(preflight_only=True)
            self.assertFalse(runner.frozen.exists())
            (repo / "vendor").mkdir()
            with self.assertRaisesRegex(ValueError, "binary is missing"):
                runner.main(preflight_only=True)
            self.assertFalse((runner.root / "run_manifest.json").exists())
            value["agent"]["binary"] = binary
            cfg.write_text(yaml.safe_dump(value))
            SuiteRunner(load_config(cfg)).main(preflight_only=True)
            self.assertTrue((runner.root / "run_manifest.json").is_file())
            self.assertFalse((runner.root / "tasks").exists())
            value["agent"]["reasoning_effort"] = "low"
            cfg.write_text(yaml.safe_dump(value))
            with self.assertRaisesRegex(ValueError, "configuration or frozen inputs changed"):
                SuiteRunner(load_config(cfg)).main(preflight_only=True)

    def test_cli_state_survives_recovery_and_only_keeps_requested_history(self):
        for keep in (False, True):
            with self.subTest(keep=keep), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                value = valid_config(base)
                if not keep:
                    value.pop("private_root")
                cfg = base / "runner.yaml"
                cfg.write_text(yaml.safe_dump(value))
                config = load_config(cfg)
                if not keep:
                    self.addCleanup(shutil.rmtree, config.private_root, ignore_errors=True)
                runner = SuiteRunner(config)
                runner.tasks = ({"id": "T01", "time_limit_minutes": 30},
                                {"id": "T02", "time_limit_minutes": 60})
                runner._summary = Mock()
                for task in runner.tasks:
                    directory = runner.root / "tasks" / task["id"]
                    (directory / "workspace/rtl").mkdir(parents=True)
                    (directory / "session.jsonl").write_text(json.dumps(
                        {"type": "init", "model": "test-model", "effort": "high"}))
                    private = config.private_root / runner.root.name / task["id"]
                    config.private_root.mkdir(mode=0o700, exist_ok=True)
                    private.mkdir(parents=True)
                    (private / "history").write_text("isolated")
                    resumed = load_config(cfg)
                    self.assertEqual(resumed.private_root, config.private_root)
                    runner._finalize_agent(task, directory, AdapterRuntime(""),
                                           {"ExitCode": 0}, 10, recovered=True)
                    self.assertEqual(private.exists(), keep)
                    self.assertTrue((directory / "submission/rtl").exists())
                    self.assertFalse((directory / "submission/history").exists())
                self.assertEqual(config.private_root.exists(), keep)

    def test_changed_config_cannot_resume_existing_trial(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value["task_order"] = ["T01"]
            repo = Path(value["repo_root"])
            for name in ("benchmark", "evaluator", "env", "vendor"):
                (repo / name).mkdir(parents=True, exist_ok=True)
            (repo / "benchmark/manifest.yaml").write_text(yaml.safe_dump({
                "suite_id": "test", "token_usage_policy": "record_only",
                "hardware_limit": {"vcpu": 1, "ram_gib": 1, "disk_gib": 1},
                "tasks": [{"id": "T01", "time_limit_minutes": 1}],
            }))
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(value, sort_keys=False))
            SuiteRunner(load_config(config_path)).initialize()
            value["agent"]["reasoning_effort"] = "max"
            config_path.write_text(yaml.safe_dump(value, sort_keys=False))
            with self.assertRaisesRegex(ValueError, "configuration or frozen inputs changed"):
                SuiteRunner(load_config(config_path)).initialize()


if __name__ == "__main__":
    unittest.main()
