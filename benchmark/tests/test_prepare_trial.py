from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmark.runner.prepare_trial import prepare
from benchmark.runner.prepare_trial import copy_public_task_materials
from benchmark.runner import prepare_trial


class PrepareTrialIsolationTest(unittest.TestCase):
    def assert_prepared_card(self, card, original):
        # A prepared task has local files beside the card, with shared public
        # CPU assets under workspace/benchmark and workspace/evaluator.
        actual = card.read_text()
        for link in re.findall(r"\]\((?![a-z]+:)([^)#]+)\)", actual):
            target = (card.parent / link).resolve()
            self.assertTrue(target.is_relative_to(card.parents[3]) and target.is_file(), link)
        restored = actual.replace("](../../../evaluator/", "](environment/evaluator/")
        restored = restored.replace("](../../", "](environment/benchmark/")
        restored = restored.replace("](public/", "](environment/public/")
        restored = restored.replace("](ppa-policy-v16.json)", "](environment/ppa-policy-v16.json)")
        self.assertEqual(restored, original)

    def assert_task_scoring(self, destination: Path) -> None:
        rules = (destination / "benchmark/README.md").read_text()
        scoring = json.loads((prepare_trial.ROOT / "evaluator/common/score_rules.json").read_text())
        components = {"Functionality": scoring["functional_total"], "PPA": scoring["ppa_points"],
                      "Completion time": scoring["time_points"]}
        self.assertIn(f"## Task scoring ({sum(components.values())} points)", rules)
        for label, maximum in components.items():
            self.assertIn(f"| {label} | {maximum} |", rules)
        self.assertIn("requires full functional credit", rules)
        self.assertIn("requires a positive PPA score", rules)
        self.assertIn(f'{scoring["candidate_delivery_error_penalty"]} points per', rules)
        self.assertIn("capped at 10 points per task", rules)
        self.assertNotIn("task_weights", rules)
        self.assertFalse(any(destination.rglob("score_rules.json")))

    def test_only_named_materials_enter_the_public_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            destination = Path(temporary) / "workspace"
            destination.mkdir()
            task = repo / "benchmark/tasks/T03"
            (task / "environment/public").mkdir(parents=True)
            (repo / "benchmark/candidate-rules.md").write_text("public contract")
            (repo / "benchmark/AGENTS.md").write_text("private maintainer checks")
            allowed = {"task.md", "public/tb.sv"}
            for name in ("instruction.md", "instruction.zh-CN.md", "AGENTS.md", "notes.json",
                         "environment/public/tb.sv", "environment/public/AGENTS.md", "environment/public/extra.sv"):
                (task / name).write_text(name)
            with patch.object(prepare_trial, "ROOT", repo):
                copy_public_task_materials("T03", destination)
            self.assertFalse(any(destination.rglob("AGENTS.md")))
            package = destination / "benchmark/tasks/T03"
            self.assertEqual({str(p.relative_to(package)) for p in package.rglob("*") if p.is_file()},
                             allowed)

    def test_default_workspace_is_english(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            prepare("T01", destination)
            path = Path("benchmark/tasks/T01/task.md")
            self.assertEqual((destination / path).read_bytes(), (prepare_trial.ROOT / path.with_name("instruction.md")).read_bytes())
            self.assertIn("## Design requirements", (destination / path).read_text())

    def test_public_file_must_be_local_and_match_its_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "inputs"
            source.mkdir()
            (source / "tb.sv").write_text("changed")
            (source / "other.sv").symlink_to(source / "tb.sv")
            for name in ("tb.sv", "other.sv", "../inputs/tb.sv", str(source / "tb.sv")):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    prepare_trial.copy_file(source, root / "output", name, "0" * 64 if name == "tb.sv" else None)
            self.assertFalse((root / "output").exists())

    def test_english_preparation_uses_complete_english_contracts_for_all_tasks(self) -> None:
        for number in range(1, 11):
            task = f"T{number:02d}"
            with self.subTest(task=task), tempfile.TemporaryDirectory() as temporary:
                destination = Path(temporary) / "workspace"
                prepare(task, destination, language="en")
                self.assert_task_scoring(destination)
                directory = destination / "benchmark/tasks" / task
                source = prepare_trial.ROOT / "benchmark/tasks" / task
                english = (source / "instruction.md").read_text()
                self.assert_prepared_card(directory / "task.md", english)
                self.assertEqual([p.name for p in directory.glob("*.md")],
                                 ["task.md"])
                self.assertEqual((directory / "public/tb.sv").read_bytes(),
                                 (prepare_trial.ROOT / "benchmark/tasks" / task / "environment/public/tb.sv").read_bytes())
                for host_only in ("public", "tasks", "common", "physical", "hidden", "reference", "fixtures"):
                    self.assertFalse((destination / "evaluator" / host_only).exists(), host_only)
                for path in (directory / "task.md",
                             destination / "benchmark/README.md", destination / "PROMPT.md"):
                    self.assertIsNone(re.search(r"[\u4e00-\u9fff]", path.read_text()), str(path))
                self.assertIn(f"benchmark/tasks/{task}/task.md", (destination / "PROMPT.md").read_text())
                self.assertFalse(any(destination.rglob("SKILL.md")))
                self.assertEqual(list(directory.parent.iterdir()), [directory])
                self.assertFalse(any(destination.rglob("qualification.json")))
                if task == "T08":
                    self.assertIn("asynchronous and active high", english)
                    self.assertIn("without waiting for a clock edge", english)
                    self.assertNotRegex(english, r"https?://")
                    self.assertTrue((destination / "rtl/mac_1g_repair.sv").is_file())
                if task == "T10":
                    self.assertIn("ST-BP/RST", english)
                    self.assertTrue((directory / "public/matmul_oracle.py").is_file())

    def test_every_candidate_task_states_its_reset_contract_explicitly(self) -> None:
        expected = {
            "T01": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T02": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T03": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T04": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T05": ("`wr_rst_n` 是该域的异步低有效复位", "`rd_rst_n` 是该域的异步低有效复位"),
            "T06": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T07": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T08": ("异步高有效复位", "不等待时钟沿"),
            "T09": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
            "T10": ("`rst_n` 为异步低有效", "无须等待 `clk` 上升沿"),
        }
        for task, phrases in expected.items():
            with self.subTest(task=task):
                destination = self.prepare(task)
                task_card = (destination / f"benchmark/tasks/{task}/task.md").read_text()
                for phrase in phrases:
                    self.assertIn(phrase, task_card)
                rules = (destination / "benchmark/README.md").read_text()
                self.assertIn("asynchronous and active low", rules)
                self.assertIn("T08 overrides that convention", rules)

    def test_all_tasks_record_tokens_without_a_token_budget(self) -> None:
        for task in (f"T{i:02d}" for i in range(1, 11)):
            with self.subTest(task=task):
                destination = self.prepare(task)
                prompt = (destination / "PROMPT.md").read_text()
                self.assertIn("no token hard limit", prompt)
                self.assertNotIn("aggregate input-plus-output budget", prompt)
                self.assertFalse((destination / f"benchmark/tasks/{task}/task.yaml").exists())
                self.assertIn("There is no token budget", (destination / "benchmark/README.md").read_text())
                self.assert_task_scoring(destination)

    def prepare(self, task: str) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        destination = Path(temporary.name) / "submission"
        prepare(task, destination, language="original")
        return destination

    def assert_common_isolation(self, destination: Path, task: str) -> None:
        task_dirs = sorted(path.name for path in (destination / "benchmark/tasks").iterdir())
        self.assertEqual(task_dirs, [task])
        self.assertTrue((destination / f"benchmark/tasks/{task}/task.md").is_file())
        self.assertFalse((destination / f"benchmark/tasks/{task}/task.zh-CN.md").exists())
        self.assert_prepared_card(destination / f"benchmark/tasks/{task}/task.md",
                                  (prepare_trial.ROOT / "benchmark/tasks" / task /
                                   "instruction.zh-CN.md").read_text())
        self.assertTrue((destination / f"benchmark/tasks/{task}/public/tb.sv").is_file())
        for host_only in ("public", "tasks", "common", "physical", "hidden", "reference", "fixtures"):
            self.assertFalse((destination / "evaluator" / host_only).exists(), host_only)
        self.assertTrue((destination / "evaluator/public_check.py").is_file())
        self.assertFalse((destination / "benchmark/manifest.yaml").exists())
        self.assertFalse((destination / "benchmark/ppa-baselines.json").exists())
        self.assertFalse((destination / "benchmark/runner/prepare_trial.py").exists())
        self.assertFalse((destination / "evaluator/README.md").exists())
        self.assertFalse((destination / "benchmark/scoring-policy.md").exists())
        rules = (destination / "benchmark/README.md").read_text()
        self.assertNotIn("tasks/T", rules)
        for name in ("rv32i_five_stage_cpu", "npu_systolic_matmul_16x16",
                     "serial_in_parallel_out_8bit", "synchronous_fifo"):
            self.assertNotIn(name, rules)
        self.assertNotIn("Kimi", rules)
        self.assertFalse(any(destination.rglob("SKILL.md")))

    def test_regular_task_contains_only_selected_task(self) -> None:
        destination = self.prepare("T03")
        self.assert_common_isolation(destination, "T03")
        self.assertFalse((destination / "benchmark/cpu").exists())

    def test_t09_keeps_only_required_cpu_public_artifacts(self) -> None:
        destination = self.prepare("T09")
        self.assert_common_isolation(destination, "T09")
        self.assertTrue((destination / "benchmark/cpu/act4/test_config.yaml").is_file())
        self.assertTrue((destination / "benchmark/sources.lock.yaml").is_file())
        self.assertTrue((destination / "benchmark/tasks/T09/public/tb_cpu_elf.sv").is_file())
        self.assertTrue((destination / "evaluator/act4_elfs/MANIFEST.json").is_file())
        self.assertFalse((destination / "evaluator/hidden/T09/t09_timing_tb.sv").exists())
        self.assertFalse(any(destination.rglob("qualification.json")))
        self.assertFalse((destination / "evaluator/reference").exists())
        self.assertFalse((destination / "benchmark/tasks/T09/FREEZE.json").exists())
        prompt = (destination / "PROMPT.md").read_text()
        rules = (destination / "benchmark/README.md").read_text()
        for text in (prompt, rules):
            self.assertNotIn("run.sh --elf", text)
            self.assertNotIn("elf_sha256", text)
        self.assertTrue((destination / "evaluator/cpu_elf_check.py").is_file())

    def test_t10_keeps_its_public_oracle_and_validation_contract(self) -> None:
        destination = self.prepare("T10")
        self.assert_common_isolation(destination, "T10")
        directory = destination / "benchmark/tasks/T10"
        self.assertEqual({f.name for f in (directory / "public").iterdir()}, {"tb.sv", "matmul_oracle.py"})
        self.assertEqual({f.name for f in directory.glob("*.json")}, {"ppa-policy-v16.json"})
        self.assertEqual([p.name for p in directory.glob("*.md")], ["task.md"])
        spec = (directory / "task.md").read_text()
        self.assertIn("ST-BP/RST", spec)
        self.assertIn("D_setup", spec)

    def test_t08_initializes_only_buggy_public_starter(self) -> None:
        destination = self.prepare("T08")
        self.assert_common_isolation(destination, "T08")
        self.assertTrue((destination / "rtl/mac_1g_repair.sv").is_file())
        self.assertTrue((destination / "rtl/files.f").is_file())
        self.assertTrue((destination / "LICENSE.upstream").is_file())
        self.assertFalse((destination / "evaluator/fixtures").exists())
        self.assertFalse((destination / "benchmark/tests/test_t08_spec.py").exists())
        self.assertFalse((destination / "evaluator/t08_validation.json").exists())
        self.assertFalse((destination / "benchmark/tasks/T08/SPEC_CHANGELOG.md").exists())
        self.assertFalse((destination / "benchmark/tasks/T08/AUTHOR_GUIDE.md").exists())
        spec = (destination / "benchmark/tasks/T08/task.md").read_text()
        self.assertNotIn("evaluator/tasks/T08", spec)
        self.assertNotIn("gpt-6.1-sol", spec)
        self.assertFalse((destination / "benchmark/tasks/T08/PROVENANCE.md").exists())
        self.assertNotRegex(spec, r"https?://")
        self.assertIn("3.0-frame-transactions", spec)
        for letter in "ABCDEFG":
            self.assertIn(f"## 附录 {letter}.", spec)
        prompt = (destination / "PROMPT.md").read_text()
        self.assertIn("no token hard limit", prompt)
        self.assertNotIn("1200000", prompt)
        self.assertIn("overrides the shared rules", prompt)
        self.assertIn("Keep your session persistent", prompt)
        self.assertIn("Generic synthesizable", prompt)
        self.assertIn("manual macro instantiation or library downloads", prompt)
        self.assertIn("2.0-lambdapdk-tdp-1ghz", spec)
        self.assertFalse((destination / "vendor").exists())

    def test_t08_chinese_trial_budget_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            prepare("T08", workspace, language="original", time_limit_minutes=90)
            spec = (workspace / "benchmark/tasks/T08/task.md").read_text()
            self.assertEqual(spec.count("90 分钟"), 2)
            self.assertIn("5,400 秒", spec)
            self.assertNotRegex(spec, "120 分钟|7,200 秒")
            self.assertIn("90 minutes", (workspace / "PROMPT.md").read_text())

    def test_t08_trial_budget_updates_the_whole_specification(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            prepare("T08", workspace, time_limit_minutes=90)
            spec = (workspace / "benchmark/tasks/T08/task.md").read_text()
            for value in ("Budget: 90 minutes", "90-minute budget", "5,400 seconds"):
                self.assertIn(value, spec)
            for value in ("120 minutes", "120-minute budget", "7,200 seconds"):
                self.assertNotIn(value, spec)
            self.assertIn("90 minutes", (workspace / "PROMPT.md").read_text())


if __name__ == "__main__":
    unittest.main()
