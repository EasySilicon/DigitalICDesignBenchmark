import copy
import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import yaml

from benchmark.runner.adapters import AntigravityAdapter, ClaudeAdapter, CodexAdapter, KimiAdapter, ZcodeAdapter
from benchmark.runner.adapters import claude_weekly_quota_rejection, make_adapter
from benchmark.runner.container import docker_command
from benchmark.runner.orchestrator import SuiteRunner
from benchmark.runner.config import load_config
from benchmark.tests.test_runner_config import valid_config


class RunnerAdapterTest(unittest.TestCase):
    def test_antigravity_keeps_credentials_private_and_admits_local_yosys(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            token = root / "oauth-token"
            token.write_text("test-credential")
            token.chmod(0o600)
            config = self.configuration(root, {
                "adapter": "antigravity", "profile": str(token), "model": "test-model-high",
            })
            adapter = AntigravityAdapter(config)
            adapter.preflight()
            task = root / "task"
            task.mkdir()
            runtime = adapter.prepare(task, root / "private-task", 60)
            adapter.before_start(task, root / "private-task", runtime)
            settings = json.loads((runtime.audit_home / "settings.json").read_text())
            self.assertIn("read_file(/usr/share/yosys)", settings["permissions"]["allow"])
            self.assertIn("read_url(*)", settings["permissions"]["deny"])
            self.assertTrue(settings["enableTerminalSandbox"])
            self.assertIn("--disable-slash-commands", runtime.shell)
            self.assertNotIn("test-credential", runtime.shell)
            self.assertEqual(list(task.iterdir()), [])
            copied_token = runtime.audit_home / adapter.token_name
            self.assertEqual(copied_token.stat().st_mode & 0o777, 0o600)
            self.assertEqual(copied_token.read_text(), token.read_text())

            rows = [
                {"event": "init", "init": {"model": config.agent.model, "agent": adapter.agent_name,
                                          "permission_mode": "proceed-in-sandbox", "cwd": "/workspace"}},
                {"event": "result", "result": {"status": "SUCCESS", "usage": {"total_tokens": 42}}},
            ]
            log = task / "session.jsonl"
            log.write_text("\n".join(map(json.dumps, rows)) + "\n")
            audit = adapter.audit(task, runtime)
            self.assertTrue(audit.binding_verified)
            self.assertTrue(audit.completed)
            self.assertEqual(audit.tokens, 42)

            rows[0]["init"]["model"] = "test-model-low"
            log.write_text("\n".join(map(json.dumps, rows)) + "\n")
            self.assertFalse(adapter.audit(task, runtime).binding_verified)

    def test_codex_terminal_completion_is_not_inferred_from_partial_messages(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = self.configuration(root, {'adapter': 'codex'})
            adapter = CodexAdapter(config)
            for terminal, completed, failed in [
                ([], False, False),
                ([{'type': 'turn.completed'}], True, False),
                ([{'type': 'turn.failed'}], False, True),
                ([{'type': 'turn.completed'}, {'type': 'turn.started'}], False, False),
                ([{'type': 'turn.completed'}, {'type': 'turn.failed'}], False, True),
            ]:
                with self.subTest(terminal=terminal):
                    rows = [{'type': 'thread.started', 'thread_id': 'session'},
                            {'type': 'turn.started'}, *terminal]
                    (root / 'session.jsonl').write_text('\n'.join(map(json.dumps, rows)) + '\n')
                    result = adapter.audit(root, None)
                    self.assertEqual(result.completed, completed)
                    self.assertEqual(result.failed, failed)

    def test_claude_oauth_is_private_and_rotation_reaches_next_fresh_task(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            credentials = root / "oauth.json"
            credentials.write_text(json.dumps({"claudeAiOauth": {
                "accessToken": "private-access", "refreshToken": "private-refresh", "expiresAt": 100}}))
            settings = root / "settings.json"
            settings.write_text('{"env": {}, "enabledPlugins": {"external@example": true}}')
            config = self.configuration(root, {"adapter": "claude", "profile": str(settings)},
                                        options={"oauth_credentials": str(credentials)})
            adapter = ClaudeAdapter(config)
            adapter.preflight()
            task = root / "candidate"
            (task / "agent_home").mkdir(parents=True)
            private = root / "private-task"
            private.mkdir()
            runtime = adapter.prepare(task, private, 60)
            # A second task prepared before the first one refreshes must receive
            # the latest shared chain at launch, rather than its prepared copy.
            next_task = root / "next-candidate"
            (next_task / "agent_home").mkdir(parents=True)
            next_private = root / "next-private"
            next_private.mkdir()
            next_runtime = adapter.prepare(next_task, next_private, 60)
            for path in task.rglob("*"):
                if path.is_file():
                    self.assertNotIn("private-access", path.read_text())
            private_settings = (private / ".claude/settings.json").read_text()
            self.assertNotIn("external@example", private_settings)
            self.assertIn("TeamCreate", runtime.shell)
            renewed = private / ".claude/.credentials.json"
            renewed.write_text(json.dumps({"claudeAiOauth": {
                "accessToken": "rotated-access", "refreshToken": "rotated-refresh", "expiresAt": 200}}))
            adapter.finalize(task, private, runtime)
            self.assertEqual(json.loads(credentials.read_text())["claudeAiOauth"]["accessToken"], "rotated-access")
            # An older task must not overwrite newer shared credentials.
            renewed.write_text(json.dumps({"claudeAiOauth": {"expiresAt": 150}}))
            adapter.finalize(task, private, runtime)
            self.assertEqual(json.loads(credentials.read_text())["claudeAiOauth"]["expiresAt"], 200)
            adapter.before_start(next_task, next_private, next_runtime)
            self.assertEqual(json.loads((next_private / ".claude/.credentials.json").read_text())[
                "claudeAiOauth"]["accessToken"], "rotated-access")

    def configuration(self, root: Path, changes: dict, *, options=None):
        value = valid_config(root)
        value["agent"].update(changes)
        value["agent"]["options"] = options or {}
        path = root / "runner.yaml"
        path.write_text(yaml.safe_dump(value, sort_keys=False))
        return load_config(path)

    def test_kimi_uses_shared_oauth_without_copying_secrets_into_trial(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            profile = root / "kimi-profile"
            (profile / "credentials").mkdir(parents=True)
            (profile / "oauth").mkdir()
            (profile / "credentials/kimi-code.json").write_text(json.dumps({
                "access_token": "secret-access", "refresh_token": "secret-refresh"}))
            (profile / "config.toml").write_text("""
[models."kimi-code/test"]
model = "test-model"
provider = "managed"
support_efforts = ["high"]
[providers.managed]
type = "kimi"
base_url = "https://example.invalid"
oauth = true
""")
            value["agent"].update(adapter="kimi", profile=str(profile),
                                  model_alias="kimi-code/test")
            config_path = root / "runner.yaml"
            config_path.write_text(yaml.safe_dump(value, sort_keys=False))
            config = load_config(config_path)
            task = root / "candidate"
            (task / "agent_home").mkdir(parents=True)
            private = root / "private-task"
            private.mkdir()
            adapter = KimiAdapter(config)
            adapter.preflight()
            runtime = adapter.prepare(task, private, 60)
            self.assertFalse(any("secret-access" in path.read_text(errors="ignore")
                                 for path in task.rglob("*") if path.is_file()))
            targets = {mount.target: mount for mount in runtime.mounts}
            self.assertFalse(targets["/home/benchmark/.kimi-code/credentials"].readonly)
            self.assertEqual(targets["/home/benchmark/.kimi-code/credentials"].source,
                             profile / "credentials")
            rendered = (task / "agent_home/.kimi-code/config.toml").read_text()
            self.assertIn('effort = "high"', rendered)
            self.assertNotIn("secret-refresh", rendered)

    def test_kimi_audit_requires_a_successful_final_turn_for_completion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = self.configuration(root, {"adapter": "kimi", "model_alias": "kimi-code/test"})
            task = root / "candidate"
            wire = task / "agent_home/.kimi-code/sessions/project/session_123/agents/main/wire.jsonl"
            wire.parent.mkdir(parents=True)
            rows = [{"type": "profile.bind", "modelAlias": "kimi-code/test", "thinkingEffort": "high"}]
            adapter = KimiAdapter(config)
            from benchmark.runner.adapters import AdapterRuntime
            for reasons, completed, failed in (([], False, False),
                                                (["interrupted"], False, False),
                                                (["completed"], True, False),
                                                (["completed", "failed"], False, True)):
                with self.subTest(reasons=reasons):
                    wire.write_text("\n".join(json.dumps(x) for x in rows + [
                        {"type": "turn.ended", "reason": reason} for reason in reasons]) + "\n")
                    audit = adapter.audit(task, AdapterRuntime(""))
                    self.assertEqual(audit.completed, completed)
                    self.assertEqual(audit.failed, failed)
                    self.assertTrue(audit.binding_verified)
            wire.write_text("\n".join(json.dumps(x) for x in rows + [
                {"type": "turn.ended", "reason": "completed"},
                {"type": "turn.started"}]) + "\n")
            self.assertFalse(adapter.audit(task, AdapterRuntime("")).completed)

    def test_codex_uses_private_auth_chain_without_candidate_limits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = root / "codex-profile"
            profile.mkdir()
            (profile / "auth.json").write_text('{"token":"secret"}')
            config = self.configuration(root, {"adapter": "codex", "profile": str(profile)})
            task = root / "candidate"
            (task / "agent_home").mkdir(parents=True)
            private = root / "private-task"
            private.mkdir()
            adapter = CodexAdapter(config)
            adapter.preflight()
            runtime = adapter.prepare(task, private, 60)
            self.assertNotIn("secret", runtime.shell)
            self.assertNotIn("max_tokens", runtime.shell)
            self.assertNotIn("--ephemeral", runtime.shell)
            self.assertTrue((private / ".codex/auth.json").is_file())
            self.assertFalse((task / "agent_home/.codex/auth.json").exists())
            self.assertIn("--dangerously-bypass-approvals-and-sandbox", runtime.shell)

            # Retain this task's native history without carrying it into the
            # next task's fresh CLI home.
            history = private / ".codex/sessions/prior.jsonl"
            history.parent.mkdir()
            history.write_text('{"type":"token_count"}\n')
            next_task = root / "next-candidate"
            next_private = root / "next-private"
            next_runtime = adapter.prepare(next_task, next_private, 60)
            self.assertEqual(history.read_text(), '{"type":"token_count"}\n')
            self.assertFalse((next_private / ".codex/sessions").exists())
            self.assertEqual(next_runtime.audit_home, next_private)
            self.assertNotEqual(runtime.mounts[-1].source, next_runtime.mounts[-1].source)
            self.assertNotIn("resume", next_runtime.shell)
            self.assertNotIn("--ephemeral", next_runtime.shell)

    def test_codex_rotated_login_is_scoped_to_its_trial(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = root / "profile"
            profile.mkdir()
            (profile / "auth.json").write_text("{}")
            config = self.configuration(root, {"adapter": "codex", "profile": str(profile)})
            first = CodexAdapter(config)
            runtime = first.prepare(root / "a", root / "private-a", 60)
            (root / "private-a/.codex/auth.json").write_text('{"rotated":true}')
            first.finalize(root / "a", root / "private-a", runtime)
            first.prepare(root / "b", root / "private-b", 60)
            self.assertEqual((root / "private-b/.codex/auth.json").read_text(), '{"rotated":true}')
            second = CodexAdapter(replace(config, trial_root=root / "other-trial"))
            second.prepare(root / "c", root / "private-c", 60)
            self.assertEqual((root / "private-c/.codex/auth.json").read_text(), "{}")
            self.assertEqual((profile / "auth.json").read_text(), "{}")

    def test_codex_offline_tools_use_enforced_network_policy_without_bypass(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = root / "profile"; profile.mkdir()
            (profile / "auth.json").write_text('{"token":"private"}')
            config = self.configuration(root, {"adapter": "codex", "profile": str(profile)},
                                        options={"network_access": False})
            task = root / "candidate"; (task / "agent_home").mkdir(parents=True)
            private = root / "private-task"; private.mkdir()
            runtime = CodexAdapter(config).prepare(task, private, 60)
            self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", runtime.shell)
            self.assertIn('permissions.benchmark-offline.network.enabled=false', runtime.shell)
            self.assertIn('approval_policy="never"', runtime.shell)
            self.assertIn('--enable use_legacy_landlock', runtime.shell)
            self.assertIn('--enable skip_host_skill_discovery', runtime.shell)
            self.assertIn('--disable multi_agent_v2', runtime.shell)
            for feature in ('apps', 'browser_use', 'computer_use', 'image_generation', 'remote_plugin'):
                self.assertIn('--disable ' + feature, runtime.shell)
            self.assertNotIn("private", " ".join(runtime.environment))

    def test_codex_rejects_invalid_or_contradictory_offline_policy(self):
        for access in (0, "false", None):
            with self.subTest(access=access), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                config = self.configuration(root, {"adapter": "codex"},
                                            options={"network_access": access})
                with self.assertRaisesRegex(ValueError, "boolean"):
                    CodexAdapter(config)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            value = valid_config(root)
            value["agent"].update(adapter="codex", options={"network_access": False})
            value["agent"]["tools"]["web"] = True
            path = root / "runner.yaml"; path.write_text(yaml.safe_dump(value))
            with self.assertRaisesRegex(ValueError, "tools.web=false"):
                CodexAdapter(load_config(path))

    def test_claude_keeps_provider_secret_outside_trial_and_adds_no_output_cap(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = root / "claude-settings.json"
            settings.write_text(json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "secret-token",
                                                      "UNRELATED_SECRET": "forbidden",
                                                      "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "17"}}))
            config = self.configuration(root, {"adapter": "claude", "profile": str(settings)})
            task = root / "candidate"
            (task / "agent_home").mkdir(parents=True)
            private = root / "private-task"
            private.mkdir()
            adapter = ClaudeAdapter(config)
            adapter.preflight()
            runtime = adapter.prepare(task, private, 60)
            self.assertNotIn("secret-token", runtime.shell)
            self.assertNotIn("MAX_OUTPUT_TOKENS", " ".join(runtime.environment))
            self.assertIn("--effort high", runtime.shell)
            self.assertFalse(any("secret-token" in path.read_text(errors="ignore")
                                 for path in task.rglob("*") if path.is_file()))
            private_settings = (private / ".claude/settings.json").read_text()
            self.assertIn("secret-token", private_settings)
            self.assertNotIn("UNRELATED_SECRET", private_settings)
            self.assertNotIn("MAX_OUTPUT_TOKENS", private_settings)

    def test_claude_explicit_api_capabilities_and_automatic_reasoning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = root / "settings.json"
            settings.write_text(json.dumps({"env": {
                "ANTHROPIC_AUTH_TOKEN": "private-token",
                "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "17"},
                "enabledPlugins": {"external@example": True}}))
            config = self.configuration(root, {"adapter": "claude", "profile": str(settings),
                "reasoning_effort": "auto"}, options={"provider_capabilities": {
                    "context_window": 524288, "response_window": 8192}})
            adapter = ClaudeAdapter(config)
            adapter.preflight()
            task, private = root / "candidate", root / "private-task"
            (task / "agent_home").mkdir(parents=True)
            private.mkdir()
            runtime = adapter.prepare(task, private, 60)
            rendered = json.loads((private / ".claude/settings.json").read_text())
            self.assertEqual(rendered["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "524288")
            self.assertEqual(rendered["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "8192")
            self.assertEqual(rendered["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "516096")
            self.assertFalse(rendered["alwaysThinkingEnabled"])
            self.assertNotIn("--effort", runtime.shell)
            self.assertNotIn("max-tokens", runtime.shell)
            self.assertNotIn("private-token", runtime.shell)
            self.assertNotIn("enabledPlugins", rendered)
            self.assertNotIn("oauth_credentials", config.agent.options)

    def test_claude_rejects_invalid_provider_capabilities(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = root / "settings.json"
            settings.write_text('{}')
            invalid = [None, {}, {"context_window": 1024},
                {"context_window": True, "response_window": 1},
                {"context_window": 1024, "response_window": -1},
                {"context_window": 1024, "response_window": 1024},
                {"context_window": 1024, "response_window": 2048},
                {"context_window": "1024", "response_window": 1},
                {"context_window": 1024, "response_window": 1, "extra": 1}]
            for capabilities in invalid:
                with self.subTest(capabilities=capabilities):
                    config = self.configuration(root, {"adapter": "claude", "profile": str(settings)},
                        options={"provider_capabilities": capabilities})
                    with self.assertRaises(ValueError):
                        ClaudeAdapter(config).preflight()
            config = self.configuration(root, {"adapter": "claude", "profile": str(settings),
                "reasoning_effort": "auto"})
            with self.assertRaises(ValueError):
                ClaudeAdapter(config).preflight()

    def test_zcode_validates_selected_model_and_effort(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime_root = root / "zcode-source"
            binary = runtime_root / "dist/zcode.cjs"
            binary.parent.mkdir(parents=True)
            binary.write_text("// bundled")
            provider = root / "provider.json"
            provider.write_text(json.dumps({"config": {"defaultModelSelection": {
                "providerId": "test-provider", "modelId": "test-model",
                "options": {"reasoningLevel": "high"}},
                "apiKey": "secret-key"}}))
            config = self.configuration(root, {"adapter": "zcode", "binary": str(binary)},
                options={"provider_config": str(provider), "runtime_root": str(runtime_root)})
            task = root / "candidate"
            (task / "agent_home").mkdir(parents=True)
            private = root / "private-task"
            private.mkdir()
            adapter = ZcodeAdapter(config)
            adapter.preflight()
            runtime = adapter.prepare(task, private, 60)
            self.assertIn("/opt/zcode-runtime/dist/zcode.cjs", runtime.shell)
            self.assertIn("--model test-provider/test-model", runtime.shell)
            self.assertIn("--json", runtime.shell)
            self.assertNotIn("--output-format", runtime.shell)
            self.assertNotIn("secret-key", runtime.shell)
            self.assertEqual(next(mount for mount in runtime.mounts
                                  if mount.target == "/run/credentials/zcode-provider.json").source,
                             provider)

    def test_zcode_audit_proves_model_effort_and_counts_final_usage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime_root = root / "zcode-source"
            binary = runtime_root / "zcode.cjs"
            runtime_root.mkdir()
            binary.write_text("// bundled")
            provider = root / "provider.json"
            provider.write_text(json.dumps({"config": {"defaultModelSelection": {
                "providerId": "test-provider", "modelId": "test-model",
                "options": {"reasoningLevel": "high"}}}}))
            config = self.configuration(root, {"adapter": "zcode", "binary": str(binary)},
                options={"provider_config": str(provider), "runtime_root": str(runtime_root)})
            task = root / "candidate"
            task.mkdir()
            (task / "session.jsonl").write_text("\n".join(json.dumps(row) for row in (
                {"type": "turn.started", "sessionId": "sess_test", "payload": {"intent": {
                    "modelSelection": {"providerId": "test-provider", "modelId": "test-model",
                                       "options": {"reasoningLevel": "high"}}}}},
                {"type": "turn.completed", "sessionId": "sess_test",
                 "payload": {"usage": {"totalTokens": 1234}}},
            )) + "\n")
            audit = ZcodeAdapter(config).audit(task, None)  # type: ignore[arg-type]
            self.assertTrue(audit.initialized)
            self.assertTrue(audit.binding_verified)
            self.assertEqual(audit.tokens, 1234)


class MCodeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        data = valid_config(root)
        self.endpoint = "https://fixture.invalid/anthropic"
        profile = root / "provider.yaml"
        profile.write_text(yaml.safe_dump({"custom_provider": {"fixture": {
            "api": "anthropic-messages", "options": {"baseURL": self.endpoint, "apiKey": "fixture-key"}}}}))
        package = root / "package"
        (package / "configs").mkdir(parents=True)
        (package / "cli.js").touch()
        (package / "configs/data-minimal.yaml").write_text(yaml.safe_dump({
            "agents": {"default": {"tools": ["read", "write", "edit", "bash", "grep", "glob"],
                                   "skills": [], "builtinTools": [], "features": {"delegation": False}}},
            "skills": {"external": {"enabled": False}}}))
        data["agent"].update(adapter="mcode", binary=str(package / "cli.js"), profile=str(profile),
                             options=dict(provider="fixture", base_url=self.endpoint))
        path = root / "runner.yaml"
        path.write_text(yaml.safe_dump(data))
        self.config = load_config(path)
        self.adapter = make_adapter(self.config)
        self.task = self.config.trial_root / "tasks/T01"
        self.private = self.config.private_root / "T01"
        for name in ("agent_home", "workspace", "tmp", "empty_skills"):
            (self.task / name).mkdir(parents=True)
        self.private.mkdir(parents=True)
        self.runtime = self.adapter.prepare(self.task, self.private, 60)
        self.log = self.task / "session.jsonl"
        self.start = dict(type="exec.started", sessionId="s", turnId="t")
        self.end = dict(self.start, type="exec.completed", result=dict(
            model=dict(providerId="custom_provider:fixture", modelId="test-model"), status="succeeded",
            usage=dict(totalTokens=26), usageTotalIncludesCacheRead=True))

    def audit(self, *events):
        with self.log.open("a") as stream:
            for event in events:
                print(json.dumps(event), file=stream)
        return self.adapter.audit(self.task, self.runtime)

    def test_direct_connection_uses_shared_network_and_private_config(self):
        self.adapter.preflight()
        cmd = docker_command(self.config, self.task, self.runtime, "candidate", cpus=1, memory_gib=2)
        self.assertEqual(cmd[cmd.index("--network") + 1], "host")
        self.assertNotIn("fixture-key", " ".join(cmd))
        self.assertNotIn(str(self.config.agent.profile), " ".join(cmd))
        self.assertIn("--model custom_provider:fixture/test-model --effort high", self.runtime.shell)
        path = self.private / "mcode/config.yaml"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        config = yaml.safe_load(path.read_text())
        options = config["custom_provider"]["fixture"]["options"]
        self.assertEqual((options["baseURL"], options["apiKey"]), (self.endpoint, "fixture-key"))
        self.assertFalse(config["skills"]["external"]["enabled"])
        self.assertEqual(config["agents"]["default"]["tools"], ["read", "write", "edit", "bash", "grep", "glob"])
        self.assertFalse(any(b"fixture-key" in f.read_bytes() for f in self.task.rglob("*") if f.is_file()))

    def test_provider_endpoint_checked_and_user_tools_ignored(self):
        self.config.agent.profile.write_text(yaml.safe_dump({
            "env": {"ANTHROPIC_BASE_URL": self.endpoint, "ANTHROPIC_API_KEY": "test"},
            "agents": {"default": {"tools": ["webSearch"]}}}))
        self.assertNotIn("webSearch", self.adapter._settings()["agents"]["default"]["tools"])
        self.config.agent.options["base_url"] = "https://different.invalid"
        with self.assertRaisesRegex(ValueError, "endpoint mismatch"):
            self.adapter.preflight()

    def test_native_chat_profile_and_web_tool_policy(self):
        profile = yaml.safe_load(self.config.agent.profile.read_text())
        profile["custom_provider"]["fixture"]["api"] = "openai-completions"
        self.config.agent.profile.write_text(yaml.safe_dump(profile))
        self.assertEqual(self.adapter._settings()["custom_provider"]["fixture"]["api"], "openai-completions")
        minimal = self.config.agent.binary.parent / "configs/data-minimal.yaml"
        data = yaml.safe_load(minimal.read_text())
        data["agents"]["default"]["features"]["webSearch"] = True
        minimal.write_text(yaml.safe_dump(data))
        with self.assertRaisesRegex(ValueError, "unexpected tools"):
            self.adapter.preflight()

    def test_native_usage_live_completion_and_recovery(self):
        db = self.runtime.audit_home / "v2/sqlite/runtime-state.sqlite"
        db.parent.mkdir(parents=True)
        connection = sqlite3.connect(db)
        self.addCleanup(connection.close)
        with connection:
            connection.execute("""CREATE TABLE local_runtime_token_usage
                (session_id, turn_id, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens)""")
            connection.executemany("INSERT INTO local_runtime_token_usage VALUES (?,?,?,?,?,?,?)", [
                ("s", "t", "custom_provider:fixture/test-model", 1, 2, 3, 4),
                ("s", "other", "other", 20, 30, 40, 50)])
        live = self.audit(self.start)
        self.assertEqual(live.tokens, 10)
        self.assertTrue(live.binding_verified)
        self.assertFalse(live.completed)
        runner = SuiteRunner(self.config)
        with self.assertRaisesRegex(RuntimeError, "no successful completion"):
            runner._finalize_agent({"id": "T01", "time_limit_minutes": 1}, self.task,
                                   self.runtime, {"ExitCode": 0}, 15)
        self.assertFalse((self.task / "agent_result.json").exists())
        with self.log.open("a") as stream:
            stream.write(json.dumps(self.end))
        self.assertFalse(self.audit().completed)
        with self.log.open("a") as stream:
            stream.write("\n")
        done = self.audit()
        self.assertTrue(done.completed)
        self.assertEqual(done.tokens, 26)
        self.assertEqual(done, self.audit())
        self.assertEqual(done, make_adapter(self.config).audit(self.task, self.runtime))

    def test_replacement_and_unrelated_completions_are_rejected(self):
        for events in [({"type": "model.replaced"}, self.end), (dict(self.end, turnId="other"),),
                       (self.end, self.end), (dict(self.end, result={"status": "succeeded", "model": {}}),)]:
            self.adapter = make_adapter(self.config)
            self.log.write_text("")
            result = self.audit(self.start, *events)
            self.assertTrue(result.failed)
            self.assertFalse(result.binding_verified)


class ClaudeWeeklyQuotaTest(unittest.TestCase):
    def rows(self):
        return [{'type': 'system', 'subtype': 'init', 'session_id': 'same-session'},
                {'type': 'rate_limit_event', 'session_id': 'same-session', 'uuid': 'event',
                 'rate_limit_info': {'status': 'rejected', 'rateLimitType': 'seven_day',
                  'resetsAt': 2000, 'overageStatus': 'rejected',
                  'unifiedWindows': {'seven_day': {'status': 'rejected', 'resetsAt': 2000},
                                    'five_hour': {'status': 'allowed_warning', 'resetsAt': 3000}}}}]

    def test_regular_weekly_rejection_uses_its_server_reset(self):
        rows = self.rows(); original = copy.deepcopy(rows)
        result = claude_weekly_quota_rejection(rows, 1000)
        self.assertEqual(result['quota_type'], 'seven_day')
        self.assertEqual(result['reason'], 'confirmed_account_weekly_quota')
        self.assertEqual(result['reset_epoch'], 2000)
        self.assertEqual(result['session_id'], 'same-session')
        self.assertEqual(rows, original)

    def test_both_rejected_windows_use_the_later_reset(self):
        rows = self.rows(); info = rows[-1]['rate_limit_info']
        info['rateLimitType'] = 'five_hour'
        info['unifiedWindows']['five_hour']['status'] = 'rejected'
        result = claude_weekly_quota_rejection(rows, 1000)
        self.assertEqual(result['reset_epoch'], 3000)
        self.assertEqual(result['blocked_windows'], {'seven_day': 2000, 'five_hour': 3000})

    def test_overage_denial_is_not_normal_quota_denial(self):
        rows = self.rows(); info = rows[-1]['rate_limit_info']
        info['status'] = 'allowed_warning'
        info['unifiedWindows']['seven_day']['status'] = 'allowed_warning'
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_latest_allowed_event_supersedes_old_rejection(self):
        rows = self.rows(); latest = copy.deepcopy(rows[-1])
        latest['rate_limit_info']['status'] = 'allowed'; rows.append(latest)
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_missing_nonfinite_past_and_boolean_reset_rejected(self):
        for value in [None, 0, 999, 1000, float('nan'), float('inf'), True]:
            rows = self.rows(); info = rows[-1]['rate_limit_info']
            info['resetsAt'] = value; info['unifiedWindows']['seven_day']['resetsAt'] = value
            with self.subTest(value=value):
                self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))
        rows = self.rows(); rows[-1]['rate_limit_info']['unifiedWindows']['five_hour'] = {'status': 'rejected'}
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_explicit_legacy_weekly_event_without_unified_windows(self):
        rows = self.rows(); del rows[-1]['rate_limit_info']['unifiedWindows']
        self.assertEqual(claude_weekly_quota_rejection(rows, 1000)['reset_epoch'], 2000)

    def test_model_specific_and_five_hour_only_events_are_not_relabelled(self):
        for kind in ['seven_day_overage_included', 'five_hour', 'unknown']:
            rows = self.rows(); info = rows[-1]['rate_limit_info']; info['rateLimitType'] = kind
            info['unifiedWindows'].pop('seven_day')
            with self.subTest(kind=kind):
                self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))

    def test_stale_session_and_malformed_event_rejected(self):
        rows = self.rows(); rows[-1]['session_id'] = 'another-session'
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))
        rows = self.rows(); rows.append({'type': 'rate_limit_event', 'rate_limit_info': None})
        self.assertIsNone(claude_weekly_quota_rejection(rows, 1000))


if __name__ == "__main__":
    unittest.main()
