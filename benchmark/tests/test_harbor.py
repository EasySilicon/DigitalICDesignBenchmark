"""Validate each standalone Harbor package outside the source tree."""
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
TASKS = tuple(f"T{i:02d}" for i in range(1, 11))
PACKAGES = ROOT / "benchmark/tasks"
VERIFIER = Path("tests/trusted/evaluator/harbor_grade.py")
api = runpy.run_path(str(PACKAGES / "T01" / VERIFIER))
reward = api["reward"]
submission_from_artifacts = api["submission_from_artifacts"]


class HarborTests(unittest.TestCase):
    def test_all_handoffs(self):
        self.assertEqual(sorted(p.name for p in PACKAGES.glob("T??")), list(TASKS))
        for task in TASKS:
            with self.subTest(task=task):
                package = PACKAGES / task
                shared = package / "tests/trusted/benchmark"
                manifest = yaml.safe_load((shared / "manifest.yaml").read_text())
                hardware = manifest["hardware_limit"]
                row, = manifest["tasks"]
                self.assertEqual(row["id"], task)
                baseline = json.loads((shared / "ppa-baselines.json").read_text())["tasks"]
                self.assertEqual(list(baseline), [task])
                self.assertEqual([seed["layout_seed"] for seed in baseline[task]["per_seed"]],
                                 manifest["ppa_measurement"]["layout_seeds"])
                meta = tomllib.loads((package / "task.toml").read_text())
                self.assertEqual(meta["metadata"]["task_id"], task)
                self.assertEqual(meta["agent"]["timeout_sec"], row["time_limit_minutes"] * 60)
                self.assertEqual(meta["agent"]["user"], "candidate")
                env = meta["environment"]
                self.assertEqual(env["cpus"], hardware["vcpu"])
                self.assertEqual(env["memory_mb"], hardware["ram_gib"] * 1024)
                self.assertEqual(env["storage_mb"], hardware["disk_gb"] * 1000)
                self.assertEqual(env["network_mode"], "no-network")
                self.assertEqual(env["docker_image"], "dicd/eda:v1")
                self.assertEqual(meta["verifier"]["environment_mode"], "separate")
                self.assertEqual(meta["artifacts"], ["/dicd-answer"])
                self.assertNotIn("environment", meta["verifier"])
                self.assertIn("/run/dicd-start", env["healthcheck"]["command"])
                self.assertIn("/run/dicd-start", meta["verifier"]["collect"][0]["command"])
                for document in ("instruction.md", "instruction.zh-CN.md"):
                    text = (package / document).read_text()
                    for link in re.findall(r"\]\((?![a-z]+:)([^)#]+)\)", text):
                        self.assertTrue((package / link).resolve().is_relative_to(package))
                        self.assertTrue((package / link).is_file(), link)
                    self.assertNotIn("TRIAL_CLOCK.json", text)
                for file in ("tests/test.sh", "solution/solve.sh", "solution/run.sh"):
                    self.assertTrue(os.access(package / file, os.X_OK))
                self.assertTrue((package / "solution/rtl/files.f").is_file())
                self.assertTrue((package / "solution/verif").is_dir())
                self.assertFalse(any((package / "solution").rglob("results.json")))
                self.assertFalse(any(p.is_symlink() for p in package.rglob("*")))
                self.assertFalse(any(p.name in {"solution", "tests", "solve.sh", "test.sh",
                                                "reference", "hidden", "results.json", "AGENTS.md"}
                                     for p in (package / "environment").rglob("*")))
                self.assertNotIn("TRIAL_CLOCK.json", (package / "environment/benchmark/README.md").read_text())

    def test_shared_verifier_code(self):
        for relative in (VERIFIER, Path("tests/trusted/evaluator/common/grading.py"),
                         Path("tests/trusted/evaluator/common/score_rules.json"),
                         Path("tests/trusted/evaluator/common/scoring.py")):
            with self.subTest(file=relative):
                self.assertEqual(len({(PACKAGES / task / relative).read_bytes() for task in TASKS}), 1)

    def test_standalone_imports_and_setup(self):
        for task in TASKS:
            with self.subTest(task=task), TemporaryDirectory() as tmp:
                package = Path(tmp) / task
                shutil.copytree(ROOT / "benchmark/tasks" / task, package)
                public = package / "environment"
                subprocess.run(["bash", public / "setup.sh"], cwd=tmp, check=True)
                self.assertEqual((public / "rtl/files.f").is_file(), task == "T08")
                trusted = package / "tests/trusted"
                self.assertEqual([p.name for p in (trusted / "evaluator/hidden").iterdir()], [task])
                if task == "T08":
                    # The verifier gets these exact views from the image under /opt/dicd.
                    shutil.copytree(ROOT / "vendor/lambdapdk_fakeram7", trusted / "vendor/lambdapdk_fakeram7")
                inputs = trusted / "benchmark/tasks" / task
                inputs.mkdir(parents=True)
                (inputs / "environment").symlink_to(public / "benchmark/tasks" / task)
                subprocess.run([sys.executable, "-I", "-B", "-c", """
import sys, importlib
sys.path.insert(0, sys.argv[1])
from evaluator.tasks.registry import TASKS
from evaluator.common.grading import Trial, grade
from evaluator.common.scoring import load_rules, ppa_provenance_valid
import json
from pathlib import Path
from evaluator.physical import route, power
from evaluator.public_check import public_dir
task = sys.argv[2]
assert task in load_rules()['tasks']
ref = json.loads((Path(sys.argv[1]) / 'benchmark/ppa-baselines.json').read_text())['tasks'][task]
assert ppa_provenance_valid(task, ref, ref)
assert task in TASKS and (public_dir(task) / 'tb.sv').is_file()
importlib.import_module('evaluator.tasks.' + task + '.check')
if task == 'T08':
    from evaluator.physical.T08.mapping import qualify_mapping
    from evaluator.tasks.T08 import stress
if task == 'T10':
    from evaluator.physical.T10 import measure, scheduler, resources
    from evaluator.physical.T10.scoring import official_reference
    official_reference()
""", trusted, task], cwd=tmp, check=True)

    def test_incomplete_transport_is_not_an_empty_answer(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            answer = root / "dicd-answer"
            answer.mkdir()
            public = root / "public"
            public.mkdir()
            (public / "rtl").mkdir()
            (public / "rtl/starter.sv").touch()
            (public / "benchmark").mkdir()
            (public / "benchmark/README.md").write_text("trusted")
            dest = root / "submission"
            with self.assertRaises(RuntimeError):
                submission_from_artifacts(answer, public, dest)
            for clock in ("nan", "-1", "", "inf"):
                (answer / ".complete").write_text(clock)
                with self.assertRaises(ValueError):
                    submission_from_artifacts(answer, public, dest)
            (answer / ".complete").write_text("2.5")
            (answer / "benchmark").mkdir()
            (answer / "benchmark/README.md").write_text("ignored")
            self.assertEqual(submission_from_artifacts(answer, public, dest), 2.5)
            self.assertFalse(list((dest / "rtl").iterdir()))
            self.assertEqual((dest / "benchmark/README.md").read_text(), "trusted")
            (answer / "rtl").mkdir()
            (answer / "rtl/files.f").symlink_to(answer / ".complete")
            with self.assertRaises(ValueError):
                submission_from_artifacts(answer, public, root / "linked")

    def test_only_complete_scores_are_rewards(self):
        valid = dict(task_id="T01", status="scored", display_score=93.75)
        self.assertEqual(reward(valid, "T01"), 0.75)
        self.assertEqual(reward(dict(valid, status="scored_candidate_failure", display_score=0), "T01"), 0)
        for change in (dict(status="functional_only"), dict(status="delivery_attribution_pending"),
                       dict(status="scored_without_time"), dict(task_id="T02"), dict(display_score=None),
                       dict(display_score=126), dict(display_score=float("nan")), dict(display_score=-1)):
            with self.assertRaises(ValueError):
                reward(valid | change, "T01")
