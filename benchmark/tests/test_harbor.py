"""Keep the Harbor handoff aligned with the public V1 trial and score contract."""
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest

import yaml

from benchmark.runner.harbor_task import ROOT, stage, tool_mounts
from evaluator.harbor_grade import reward, submission_from_artifacts


class HarborTests(unittest.TestCase):
    def test_all_handoffs(self):
        manifest = yaml.safe_load((ROOT / "benchmark/manifest.yaml").read_text())
        hardware = manifest["hardware_limit"]
        with TemporaryDirectory() as tmp:
            for row in manifest["tasks"]:
                task = row["id"]
                with self.subTest(task=task):
                    package = stage(task, Path(tmp) / task)
                    meta = tomllib.loads((package / "task.toml").read_text())
                    env = meta["environment"]
                    self.assertEqual(env["cpus"], hardware["vcpu"])
                    self.assertEqual(env["memory_mb"], hardware["ram_gib"] * 1024)
                    self.assertEqual(env["storage_mb"], hardware["disk_gb"] * 1000)
                    self.assertEqual(env["network_mode"], "no-network")
                    self.assertEqual(meta["verifier"]["environment_mode"], "separate")
                    work = package / "environment"
                    card = work / "benchmark/tasks" / task / "task.md"
                    instruction = package / "instruction.md"
                    rendered = instruction.read_text().replace(f"](environment/benchmark/tasks/{task}/", "](")
                    self.assertIn(card.read_text(), rendered)
                    for document in (instruction, card):
                        for link in re.findall(r"\]\((?![a-z]+:)([^)#]+)\)", document.read_text()):
                            self.assertTrue((document.parent / link).is_file(), link)
                    self.assertEqual(list(work.rglob("task.md")), [card])
                    self.assertNotIn("TRIAL_CLOCK.json", (package / "instruction.md").read_text())
                    self.assertFalse(any(p.name in {"solution", "tests", "solve.sh", "test.sh",
                                                   "reference", "hidden", "results.json", "AGENTS.md"}
                                         for p in work.rglob("*")))
                    self.assertEqual((work / "rtl/files.f").exists(), task == "T08")
                    for file in ("tests/test.sh", "solution/solve.sh", "solution/run.sh"):
                        self.assertTrue(os.access(package / file, os.X_OK))
                    self.assertIn(f" {task} ", (package / "tests/test.sh").read_text())
                    self.assertTrue((package / "solution/rtl/files.f").is_file())
                    self.assertTrue((package / "solution/verif").is_dir())
                    self.assertFalse(any((package / "solution").rglob("results.json")))

    def test_chinese_card_and_existing_output(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            p = stage("T08", out, language="original")
            self.assertIn("设计需求", (p / "instruction.md").read_text())
            with self.assertRaises(FileExistsError):
                stage("T01", out)

    def test_refuse_checkout_mount(self):
        with TemporaryDirectory() as tmp:
            for source in (ROOT, ROOT.parent, ROOT / "evaluator"):
                with self.assertRaises(ValueError):
                    tool_mounts({"readonly_mounts": [{"source": str(source), "target": "/opt/tools"}]},
                                Path(tmp) / "tools.yaml", Path(tmp) / "output")

    def test_incomplete_transport_is_not_an_empty_answer(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts = root / "artifacts"
            answer = artifacts / "dicd-answer"
            answer.mkdir(parents=True)
            meta = artifacts / "manifest.json"
            for status in ("failed", "ok"):
                meta.write_text(json.dumps([dict(source="/dicd-answer", status=status)]))
                with self.assertRaises(RuntimeError):
                    submission_from_artifacts("T08", artifacts, root / "submission")
            (answer / ".complete").touch()
            (answer / "benchmark").mkdir()
            (answer / "benchmark/README.md").write_text("ignored")
            dest = root / "submission"
            submission_from_artifacts("T08", artifacts, dest)
            self.assertFalse(list((dest / "rtl").iterdir()))
            self.assertNotEqual((dest / "benchmark/README.md").read_text(), "ignored")
            (answer / "rtl").mkdir()
            (answer / "rtl/files.f").symlink_to(meta)
            with self.assertRaises(ValueError):
                submission_from_artifacts("T01", artifacts, root / "linked")

    def test_only_complete_scores_are_rewards(self):
        valid = dict(task_id="T01", status="scored", display_score=93.75)
        self.assertEqual(reward(valid, "T01"), 0.75)
        self.assertEqual(reward(dict(valid, status="scored_candidate_failure", display_score=0), "T01"), 0)
        for change in (dict(status="functional_only"), dict(status="delivery_attribution_pending"),
                       dict(status="scored_without_time"), dict(task_id="T02"), dict(display_score=None),
                       dict(display_score=126), dict(display_score=float("nan")), dict(display_score=-1)):
            with self.assertRaises(ValueError):
                reward(valid | change, "T01")
