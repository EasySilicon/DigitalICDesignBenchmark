import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from benchmark.runner.config import ADAPTERS, load_config
from benchmark.runner.adapters import make_adapter
from benchmark.runner.workspace import REPO, initialize_workspace


def valid_config(root: Path) -> dict:
    repo = root / "repo"
    repo.mkdir(exist_ok=True)
    binary = root / "fake-agent"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    return {
        "schema_version": 1,
        "trial_root": str(root / "trial"),
        "repo_root": str(repo),
        "private_root": str(root / "private"),
        "image": "ubuntu:24.04",
        "task_order": ["T01", "T02"],
        "tool_path": "/usr/bin:/bin",
        "readonly_mounts": [],
        "agent": {
            "adapter": "fake", "model": "test-model", "reasoning_effort": "high",
            "binary": str(binary), "profile": None, "model_alias": None,
            "skills": {"builtin": False, "user": False, "external": False},
            "tools": {"web": False, "multi_agent": False, "allowed": []},
            "options": {},
        },
        "grader": {"command": ["python3", "grade.py", "{task_id}"],
                   "lock": str(root / "evaluator.grade.lock")},
    }


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "dicd work"
        self.orfs = self.root / "orfs"
        (self.orfs / "flow").mkdir(parents=True)
        (self.orfs / "flow/Makefile").touch()
        env = patch.dict(os.environ, {"PATH": str(self.root), "ORFS_ROOT": str(self.orfs)}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_init_command_and_repeat_do_not_touch_existing_state(self):
        command = [sys.executable, "-B", "-m", "benchmark.runner", "init", str(self.work)]
        result = subprocess.run(command, cwd=REPO, capture_output=True, text=True, check=True)
        path = self.work / "config/runner.yaml"
        self.assertIn(str(path), result.stdout)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        cfg = load_config(path)
        self.assertEqual(cfg.repo_root, REPO)
        self.assertEqual(cfg.orfs_root, self.orfs)
        self.assertEqual(cfg.trial_root, self.work / "trials/runner")
        self.assertEqual(cfg.grader.lock, self.work / "locks/physical-grade.lock")
        self.assertFalse(cfg.trial_root.exists())
        self.assertFalse(cfg.private_root.exists())
        self.assertFalse((self.work / "private").exists())
        path.write_text("# user edits")
        self.assertNotEqual(subprocess.run(command, cwd=REPO, capture_output=True).returncode, 0)
        self.assertEqual(path.read_text(), "# user edits")
        path.unlink()
        cfg.trial_root.mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            initialize_workspace(self.work)

    def test_named_trials_and_optional_private_storage(self):
        first = load_config(initialize_workspace(self.work, name="one"))
        second = load_config(initialize_workspace(self.work, name="two", keep_private=True))
        self.assertEqual(first.grader.lock, second.grader.lock)
        self.assertNotEqual(first.trial_root, second.trial_root)
        self.assertTrue(first.temporary_private)
        self.assertFalse(second.temporary_private)
        self.assertEqual(second.private_root, self.work / "private")
        self.assertEqual(second.private_root.stat().st_mode & 0o777, 0o700)

    def test_adapter_examples_are_separate_and_do_not_execute_binaries(self):
        for name in sorted(ADAPTERS - {"fake"}):
            with self.subTest(adapter=name):
                binary = self.root / ("agy" if name == "antigravity" else name)
                binary.write_text("#!/bin/sh\nexit 1\n")
                binary.chmod(0o755)
                path = initialize_workspace(self.work, name=name, adapter=name)
                raw = yaml.safe_load(path.read_text())
                raw["agent"]["model"] = "test-model"
                path.write_text(yaml.safe_dump(raw))
                cfg = load_config(path)
                self.assertEqual(cfg.agent.binary, binary)
                self.assertEqual(make_adapter(cfg).name, name)
                self.assertFalse(cfg.agent.skills.user or cfg.agent.skills.external)
                self.assertFalse(cfg.agent.tools.web or cfg.agent.tools.multi_agent)
                if name != "kimi":
                    self.assertIsNone(cfg.agent.model_alias)
                    self.assertFalse(cfg.agent.skills.builtin)

    def test_invalid_paths_and_explicit_tool_discovery(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            initialize_workspace(REPO / "generated")
        for name in ("../escape", "..", "/tmp", "a/b", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                initialize_workspace(self.work, name=name)
        with self.assertRaisesRegex(ValueError, "flow/Makefile"):
            initialize_workspace(self.work, orfs_root=self.root / "missing")
        self.assertFalse(self.work.exists())
        self.work.mkdir()
        (self.work / "config").symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "directory inside"):
            initialize_workspace(self.work)
        (self.work / "config").unlink()
        suite = self.root / "eda"
        (suite / "bin").mkdir(parents=True)
        (suite / "bin/yosys").touch()
        del os.environ["ORFS_ROOT"]
        os.environ.update(FLOW_HOME=str(self.orfs / "flow"), OSS_CAD_SUITE=str(suite))
        cfg = load_config(initialize_workspace(self.work))
        self.assertEqual(cfg.orfs_root, self.orfs)
        self.assertIn(suite, [mount.source for mount in cfg.readonly_mounts])


class RunnerConfigTest(unittest.TestCase):
    def test_grader_override_requires_task_and_owns_compiler_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            grader = value["grader"]
            grader["t10_compiler_root"] = str(root / "compiler")
            for command in (grader["command"], [], None, ["grade"]):
                grader["command"] = command
                with self.assertRaisesRegex(ValueError, "grader"):
                    load_config(self.write(root, value))
            del grader["command"]
            config = load_config(self.write(root, value))
            self.assertEqual(config.grader.t10_compiler_root, root / "compiler")

    def test_grader_cpu_weight_is_explicit_and_bounded(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            self.assertIsNone(load_config(self.write(root, value)).grader.cpu_weight)
            value['grader']['cpu_weight'] = 10000
            self.assertEqual(load_config(self.write(root, value)).grader.cpu_weight, 10000)
            for invalid in (True, 0, -1, 10001, '10000'):
                with self.subTest(invalid=invalid):
                    value['grader']['cpu_weight'] = invalid
                    with self.assertRaisesRegex(ValueError, 'cpu_weight'):
                        load_config(self.write(root, value))

    def write(self, root: Path, value: dict) -> Path:
        path = root / "runner.yaml"
        path.write_text(yaml.safe_dump(value, sort_keys=False))
        return path

    def test_valid_config_has_no_local_resource_or_token_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = load_config(self.write(root, valid_config(root)))
            self.assertEqual(config.agent.model, "test-model")
            self.assertEqual(config.task_language, "en")
            original = dict(valid_config(root), task_language="original")
            self.assertEqual(load_config(self.write(root, original)).task_language, "original")
            self.assertEqual(config.task_order, ("T01", "T02"))
            self.assertFalse(hasattr(config, "token_limit"))
            self.assertFalse(hasattr(config, "memory_gib"))

    def test_rejects_unapproved_token_or_turn_limits_even_in_options(self):
        for key in ("token_limit", "aggregate_token_cap", "max_turns", "max_budget_usd"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                value = valid_config(root)
                value["agent"]["options"] = {key: 1}
                with self.assertRaisesRegex(ValueError, "not an approved benchmark setting"):
                    load_config(self.write(root, value))

    def test_skill_and_tool_policy_must_be_explicit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            del value["agent"]["skills"]["builtin"]
            with self.assertRaisesRegex(ValueError, "explicitly true or false"):
                load_config(self.write(root, value))

    def test_trial_and_private_state_must_stay_outside_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value["trial_root"] = str(root / "repo/trial")
            with self.assertRaisesRegex(ValueError, "trial_root and repo_root must not overlap"):
                load_config(self.write(root, value))
            value = valid_config(root)
            value["private_root"] = str(root / "repo/private")
            with self.assertRaisesRegex(ValueError, "private_root and repo_root must not overlap"):
                load_config(self.write(root, value))

    def test_trial_or_private_root_cannot_be_an_ancestor_of_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value["trial_root"] = str(root)
            value["private_root"] = str(root.parent / (root.name + "-private"))
            with self.assertRaisesRegex(ValueError, "trial_root and repo_root must not overlap"):
                load_config(self.write(root, value))


if __name__ == "__main__":
    unittest.main()
