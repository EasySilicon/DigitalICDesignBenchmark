"""Validate each standalone Harbor package outside the source tree."""
import hashlib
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
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TASKS = tuple(f"T{i:02d}" for i in range(1, 11))
PACKAGES = ROOT / "benchmark/tasks"
VERIFIER = Path("tests/trusted/grade.py")
api = runpy.run_path(str(PACKAGES / "T01" / VERIFIER))
reward = api["reward"]
submission_from_artifacts = api["submission_from_artifacts"]


class HarborTests(unittest.TestCase):
    def test_all_handoffs(self):
        self.assertEqual(sorted(p.name for p in PACKAGES.glob("T??")), list(TASKS))
        for task in TASKS:
            with self.subTest(task=task):
                package = PACKAGES / task
                trusted = package / "tests/trusted"
                self.assertEqual({p.name for p in trusted.iterdir() if p.name != "__pycache__"},
                                 {"grade.py", "common", "delivery", "functional", "ppa", "score"})
                self.assertIn(f"/tests/trusted/grade.py {task}", (package / "tests/test.sh").read_text())
                config = json.loads((trusted / "ppa/config.json").read_text())
                self.assertEqual(config["task_id"], task)
                baseline = json.loads((trusted / "ppa/reference.json").read_text())["tasks"]
                self.assertEqual(list(baseline), [task])
                self.assertEqual([seed["layout_seed"] for seed in baseline[task]["per_seed"]],
                                 config["layout_seeds"])
                meta = tomllib.loads((package / "task.toml").read_text())
                self.assertEqual(meta["metadata"]["task_id"], task)
                self.assertEqual(meta["agent"]["timeout_sec"], config["time_limit_seconds"])
                self.assertEqual(meta["agent"]["user"], "candidate")
                env = meta["environment"]
                self.assertEqual(env["cpus"], 16)
                self.assertEqual(env["memory_mb"], 40 * 1024)
                self.assertEqual(env["storage_mb"], 20_000)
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
        for relative in (VERIFIER, Path("tests/trusted/common/grading.py"),
                         Path("tests/trusted/common/public_check.py"),
                         Path("tests/trusted/functional/registry.py"),
                         Path("tests/trusted/ppa/grading.py"),
                         Path("tests/trusted/ppa/power.py"),
                         Path("tests/trusted/ppa/route.py"),
                         Path("tests/trusted/delivery/delivery_check.py"),
                         Path("tests/trusted/delivery/delivery_policy.py"),
                         Path("tests/trusted/score/rules.json"),
                         Path("tests/trusted/score/scoring.py")):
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
                if task in {"T02", "T04"}:
                    smoke = public / f"evaluator/public/tb_{task}.sv"
                    self.assertTrue(smoke.is_file(), "the solution would skip its public smoke tests")
                    self.assertEqual(smoke.read_bytes(), (public / "public/tb.sv").read_bytes())
                trusted = package / "tests/trusted"
                self.assertTrue(list((trusted / "functional").glob("*.sv")))
                subprocess.run([sys.executable, "-IB", trusted / "functional/check.py", "--help"],
                               cwd=tmp, stdout=subprocess.DEVNULL, check=True)
                if task == "T08":
                    # The verifier gets these exact views from the image under /opt/dicd.
                    shutil.copytree(ROOT / "vendor/lambdapdk_fakeram7", trusted / "vendor/lambdapdk_fakeram7")
                subprocess.run([sys.executable, "-I", "-B", "-c", """
import sys, importlib
sys.path.insert(0, sys.argv[1])
from functional.registry import TASKS
from common.grading import Trial, grade
from score.scoring import load_rules, ppa_provenance_valid, ppa_score
import json
from pathlib import Path
from ppa import route, power
from common.public_check import public_dir
task = sys.argv[2]
assert task in load_rules()['tasks']
ref = json.loads((Path(sys.argv[1]) / 'ppa/reference.json').read_text())['tasks'][task]
assert ppa_provenance_valid(task, ref, ref)
assert ppa_score(ref, ref) == load_rules()['ppa_reference_points']
trial = Trial.from_paths(task, Path(sys.argv[1]), Path.cwd(), Path.cwd(), elapsed=0)
assert tuple(row['layout_seed'] for row in ref['per_seed']) == trial.seeds
assert task in TASKS and (public_dir(task) / 'tb.sv').is_file()
importlib.import_module('functional.check')
if task == 'T08':
    from ppa.sram.mapping import qualify_mapping
    from functional import stress
if task == 'T09':
    from functional.oracle import ELFS, ORACLES, TB
    assert TB.is_file() and (ELFS / "MANIFEST.json").is_file() and (ORACLES / "MANIFEST.json").is_file()
if task == 'T10':
    from ppa.array import measure, scheduler, resources
    from ppa.array.scoring import official_reference
    assert official_reference() == ref
""", trusted, task], cwd=tmp, check=True)

    def test_t10_power_workload(self):
        # V16 binds the generator and oracle paths as well as the vector contents.
        with TemporaryDirectory() as tmp:
            package = Path(tmp) / "T10"
            shutil.copytree(PACKAGES / "T10", package)
            trusted = package / "tests/trusted"
            ref = json.loads((trusted / "ppa/reference.json").read_text())["tasks"]["T10"]
            vectors = Path(tmp) / "vectors"
            subprocess.run([sys.executable, "-IB", trusted / "functional/power_vectors.py", vectors],
                           cwd=tmp, stdout=subprocess.DEVNULL, check=True)
            self.assertEqual(hashlib.sha256((vectors / "manifest.json").read_bytes()).hexdigest(),
                             ref["workload_sha256"])
            digest = hashlib.sha256()
            for name in ("a", "b", "as", "bs", "mode", "phase"):
                payload = (vectors / f"{name}.mem").read_bytes()
                digest.update(name.encode())
                digest.update(len(payload).to_bytes(8, "big"))
                digest.update(payload)
            self.assertEqual(digest.hexdigest(), ref["workload_parameters"]["vectors_sha256"])

    def test_delivery_replay_deadlines(self):
        # The T08 reference needs over ten minutes for a cold Yosys elaboration.
        with TemporaryDirectory() as tmp, patch.dict(sys.modules), patch.object(sys, "path", [
                str(PACKAGES / "T08/tests/trusted"), *sys.path]):
            from delivery import delivery_check as checks

            submission = Path(tmp) / "submission"
            submission.mkdir()
            (submission / "run.sh").touch(mode=0o755)

            def long_run(path, args, seed, timeout):
                if timeout < 629:
                    raise subprocess.TimeoutExpired("run.sh", timeout)
                result = {"tests": [dict(name="smoke", seed=seed, passed=True)],
                          "tool_versions": {"sim": "1"}, "elapsed_seconds": 629}
                return 0, result, ""

            with patch.object(checks, "inspect_contract", return_value=checks.assessment()), \
                    patch.object(checks, "run_entry", side_effect=long_run) as run:
                report = checks.check_seeds("T08", submission)
                self.assertTrue(report["delivery_qualified"], report["findings"])
                self.assertEqual([call.args[2] for call in run.call_args_list], [11, 11, 29, 29, 47, 47])
                total = sum(call.args[3] for call in run.call_args_list)
                short = checks.check_seeds("T08", submission, seeds=[11], timeout=1)
                self.assertFalse(short["delivery_qualified"])
                self.assertEqual(short["delivery_assessment"]["errors"][0]["attribution"], "pending")

            reply = subprocess.CompletedProcess([], 0, json.dumps(report))
            trial = SimpleNamespace(task="T08", submission=submission)
            with patch.object(shutil, "chown"), patch.object(subprocess, "run", return_value=reply) as launch:
                api["replay"](trial)
                self.assertGreater(launch.call_args.kwargs["timeout"], total)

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
