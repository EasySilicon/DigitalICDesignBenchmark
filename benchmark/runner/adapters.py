"""Agent-CLI adapters for the common trial orchestration core."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import tomllib
import uuid
from typing import Any
from urllib.parse import urlsplit

import yaml

from .config import AgentConfig, RunnerConfig

TASK_TIMEOUT_GRACE_SECONDS = 15


@dataclass(frozen=True)
class Mount:
    source: Path
    target: str
    readonly: bool = True


@dataclass(frozen=True)
class AdapterRuntime:
    shell: str
    mounts: tuple[Mount, ...] = ()
    environment: tuple[str, ...] = ()
    audit_home: Path | None = None


@dataclass(frozen=True)
class AuditResult:
    initialized: bool
    failed: bool
    session_id: str | None
    tokens: int | None
    binding_verified: bool
    completed: bool = False


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return "{" + ", ".join(json.dumps(str(key)) + " = " + toml_value(child)
                                  for key, child in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(child) for child in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def _json_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(errors="replace") as stream:
        for line in stream:
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_name(target.name + ".tmp-" + str(uuid.uuid4()))
    shutil.copy2(source, temporary)
    temporary.chmod(0o600)
    temporary.replace(target)


def _runtime_root(binary: Path) -> Path:
    """Return the smallest self-contained package root for a resolved CLI path."""
    for parent in binary.parents:
        if (parent / "package.json").is_file():
            return parent
        if parent.name == "node_modules":
            break
    return binary.parent


def _runtime_mount(binary: Path, target_root: str = "/opt/agent/runtime",
                   root: Path | None = None) -> tuple[Mount, str]:
    root = (root or _runtime_root(binary)).resolve()
    binary = binary.resolve()
    try:
        relative = binary.relative_to(root)
    except ValueError as error:
        raise ValueError(f"agent binary is outside its runtime root: {binary}") from error
    return Mount(root, target_root), target_root + "/" + relative.as_posix()


def _node_mount() -> tuple[Mount, str]:
    value = shutil.which("node")
    if not value:
        raise ValueError("this Agent CLI requires a host Node.js executable")
    node = Path(value).resolve()
    if not node.is_file():
        raise ValueError(f"Node.js executable is missing: {node}")
    return Mount(node, "/opt/agent-node/node"), "/opt/agent-node/node"


class Adapter:
    name = "base"
    requires_completion_event = False

    def __init__(self, config: RunnerConfig):
        self.config = config
        self.agent = config.agent
        allowed_options = {"mcode": {"provider", "base_url", "thinking"},
                           "codex": {"network_access"},
                           "zcode": {"provider_config", "runtime_root"},
                           "claude": {"oauth_credentials", "provider_capabilities"}}.get(self.name, set())
        unknown_options = sorted(set(self.agent.options) - allowed_options)
        if unknown_options:
            raise ValueError(f"unsupported {self.name} adapter options: {', '.join(unknown_options)}")
        if self.agent.skills.user or self.agent.skills.external:
            raise ValueError("user/external Skills require a separately reviewed adapter; "
                             "the official runner does not silently mount host Skills")
        if self.name in {"codex", "fake", "antigravity"} and self.agent.skills.builtin:
            raise ValueError(f"{self.name} adapter cannot prove a built-in Skill policy")
        if self.agent.tools.allowed and self.name not in {"kimi", "claude"}:
            raise ValueError(f"{self.name} adapter does not support a reviewed tool allowlist")
        if self.name != "kimi" and self.agent.model_alias is not None:
            raise ValueError(f"{self.name} adapter does not use agent.model_alias")

    def preflight(self) -> None:
        if not self.agent.binary.is_file():
            raise ValueError(f"agent binary is missing: {self.agent.binary}")

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        raise NotImplementedError

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        raise NotImplementedError

    def finalize(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        return None

    def before_start(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        return None

    def _wrapped(self, invocation: str, seconds: int) -> str:
        return ("while [ ! -f /tmp/start_trial ]; do sleep 0.1; done; "
                f"exec timeout --signal=INT --kill-after={TASK_TIMEOUT_GRACE_SECONDS}s "
                f"{seconds}s {invocation}")


class KimiAdapter(Adapter):
    name = "kimi"

    def preflight(self) -> None:
        super().preflight()
        if self.agent.profile is None or not (self.agent.profile / "config.toml").is_file():
            raise ValueError("Kimi adapter requires agent.profile with config.toml")
        if not self.agent.model_alias:
            raise ValueError("Kimi adapter requires agent.model_alias")
        if not (self.agent.profile / "credentials").is_dir():
            raise ValueError("Kimi profile is missing credentials/")
        credentials = self.agent.profile / "credentials/kimi-code.json"
        try:
            value = json.loads(credentials.read_text())
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError("Kimi OAuth credentials are unreadable") from error
        if not value.get("access_token") or not value.get("refresh_token"):
            raise ValueError("Kimi OAuth credentials are empty")

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        profile = self.agent.profile
        assert profile is not None and self.agent.model_alias is not None
        host = tomllib.loads((profile / "config.toml").read_text())
        if self.agent.model_alias not in host.get("models", {}):
            raise ValueError(f"Kimi model alias is absent from profile: {self.agent.model_alias}")
        model = dict(host["models"][self.agent.model_alias])
        if model.get("model") != self.agent.model:
            raise ValueError("Kimi alias resolves to a different model")
        efforts = model.get("support_efforts", [])
        if efforts and self.agent.reasoning_effort not in efforts:
            raise ValueError("requested Kimi reasoning effort is not supported by the profile")
        provider_name = model.get("provider")
        provider = host.get("providers", {}).get(provider_name)
        if not isinstance(provider, dict) or not provider.get("oauth") or provider.get("api_key"):
            raise ValueError("Kimi runner accepts the managed OAuth profile, not embedded API keys")
        home = task_dir / "agent_home/.kimi-code"
        home.mkdir(parents=True, mode=0o700)
        (home / "credentials").mkdir(mode=0o700)
        if (profile / "oauth").is_dir():
            (home / "oauth").mkdir(mode=0o700)
        model["default_effort"] = self.agent.reasoning_effort
        disabled = []
        if not self.agent.tools.web:
            disabled += ["WebSearch", "FetchURL"]
        if not self.agent.tools.multi_agent:
            disabled += ["Agent", "AgentSwarm"]
        disabled.append("mcp__*")
        lines = [
            "default_model = " + json.dumps(self.agent.model_alias),
            "builtin_product_skills = " + toml_value(self.agent.skills.builtin),
            "[thinking]", "enabled = true",
            "effort = " + json.dumps(self.agent.reasoning_effort),
            "[models." + json.dumps(self.agent.model_alias) + "]",
        ]
        lines += [json.dumps(key) + " = " + toml_value(value) for key, value in model.items()]
        lines += ["[providers." + json.dumps(provider_name) + "]"]
        lines += [json.dumps(key) + " = " + toml_value(value) for key, value in provider.items()
                  if key in {"type", "base_url", "oauth"}]
        lines += ["[tools]", "disabled = " + toml_value(disabled)]
        config = home / "config.toml"
        config.write_text("\n".join(lines) + "\n")
        config.chmod(0o600)
        for name in ("device_id", "region"):
            if (profile / name).is_file():
                _copy_file(profile / name, home / name)
        agent_file = None
        if self.agent.tools.allowed:
            agents = home / "agents"
            agents.mkdir(mode=0o700)
            agent_file = agents / "benchmark.md"
            tools = ", ".join(self.agent.tools.allowed)
            agent_file.write_text(
                f"---\nname: benchmark\n"
                "description: Isolated benchmark task agent\n"
                f"tools: [{tools}]\n---\nFollow PROMPT.md.\n"
            )
            agent_file.chmod(0o600)
        binary_mount, binary_target = _runtime_mount(self.agent.binary)
        args = [binary_target, "-m", self.agent.model_alias,
                "--skills-dir", "/empty_skills", "--output-format", "stream-json",
                "--prompt", "$(< /workspace/PROMPT.md)"]
        invocation = " ".join(shlex.quote(arg) if not arg.startswith("$(<") else '"' + arg + '"'
                              for arg in args)
        if agent_file is not None:
            invocation += " --agent-file /home/benchmark/.kimi-code/agents/benchmark.md"
        mounts = [binary_mount,
                  # One shared mutable OAuth directory prevents divergent refresh-token copies.
                  Mount(profile / "credentials", "/home/benchmark/.kimi-code/credentials", False)]
        if (profile / "oauth").is_dir():
            mounts.append(Mount(profile / "oauth", "/home/benchmark/.kimi-code/oauth", False))
        return AdapterRuntime(
            shell=self._wrapped(invocation, seconds),
            mounts=tuple(mounts),
            environment=("KIMI_CODE_HOME=/home/benchmark/.kimi-code",),
            audit_home=task_dir / "agent_home",
        )

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        initialized = failed = binding = completed = False
        session_id = None
        tokens = 0
        usage_records = 0
        for row in _json_rows(task_dir / "session.jsonl"):
            if row.get("role") == "assistant":
                initialized = True
            session_id = row.get("session_id") or session_id
        wires = list((task_dir / "agent_home/.kimi-code/sessions").glob("*/session_*/agents/main/wire.jsonl"))
        if len(wires) > 1:
            return AuditResult(initialized, True, session_id, None, False)
        for row in _json_rows(wires[0]) if wires else []:
            kind = row.get("type")
            if kind == "profile.bind":
                binding = (row.get("modelAlias") == self.agent.model_alias and
                           row.get("thinkingEffort") == self.agent.reasoning_effort)
                active = set(row.get("activeToolNames") or [])
                if self.agent.tools.allowed and not active <= set(self.agent.tools.allowed):
                    binding = False
                if not self.agent.tools.web and active & {"WebSearch", "FetchURL", "WebFetch"}:
                    binding = False
                if not self.agent.tools.multi_agent and active & {"Agent", "AgentSwarm", "Task"}:
                    binding = False
                session_id = wires[0].parents[2].name
            elif kind == "usage.record":
                initialized = True
                usage_records += 1
                usage = row.get("usage", {})
                tokens += sum(int(usage.get(key) or 0) for key in
                              ("inputOther", "output", "inputCacheRead", "inputCacheCreation"))
            elif kind == "turn.started":
                completed = False
            elif kind == "turn.ended":
                completed = row.get("reason") == "completed"
                if row.get("reason") not in ("completed", "interrupted"):
                    failed = True
        return AuditResult(initialized, failed, session_id,
                           tokens if usage_records else None, binding, completed)


class CodexAdapter(Adapter):
    name = "codex"

    def __init__(self, config: RunnerConfig):
        super().__init__(config)
        access = self.agent.options.get("network_access")
        if "network_access" in self.agent.options and type(access) is not bool:
            raise ValueError("Codex network_access must be a boolean")
        if access is False and self.agent.tools.web:
            raise ValueError("Codex network_access=false also requires tools.web=false")

    def preflight(self) -> None:
        super().preflight()
        if self.agent.profile is None or not (self.agent.profile / "auth.json").is_file():
            raise ValueError("Codex adapter requires agent.profile with auth.json")

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        assert self.agent.profile is not None
        private_home = private_dir / ".codex"
        private_home.mkdir(parents=True, mode=0o700)
        (task_dir / "agent_home/.codex").mkdir(parents=True, mode=0o700)
        chain = self.config.private_root / self.config.trial_root.name / "auth_current/codex"
        chain.mkdir(parents=True, exist_ok=True, mode=0o700)
        source = chain / "auth.json"
        if not source.is_file():
            _copy_file(self.agent.profile / "auth.json", source)
        _copy_file(source, private_home / "auth.json")
        installation = self.agent.profile / "installation_id"
        if installation.is_file():
            _copy_file(installation, private_home / "installation_id")
        switches = ["--ignore-user-config", "--skip-git-repo-check"]
        if not self.agent.skills.user and not self.agent.skills.external:
            switches += ["--enable", "skip_host_skill_discovery", "--disable", "skill_search",
                         "--disable", "skill_mcp_dependency_install", "--disable", "plugins",
                         "--disable", "plugin_sharing"]
        if not self.agent.tools.multi_agent:
            switches += ["--disable", "multi_agent", "--disable", "multi_agent_v2"]
        if not self.agent.tools.web:
            switches += ["-c", 'web_search="disabled"']
            # Recent Codex releases also expose server-side apps and browser
            # tools, which are independent of shell-command network access.
            for feature in ("apps", "browser_use", "browser_use_external",
                            "browser_use_full_cdp_access", "in_app_browser",
                            "computer_use", "image_generation", "remote_plugin"):
                switches += ["--disable", feature]
        if self.agent.options.get("network_access") is False:
            # Docker already bounds filesystem access to the isolated mounts.
            # Keep that boundary and let Codex's Linux command sandbox deny
            # network sockets, while the CLI itself can reach its model service.
            switches += ["--enable", "use_legacy_landlock",
                         "-c", 'default_permissions="benchmark-offline"',
                         "-c", 'permissions.benchmark-offline.filesystem={":root"="write"}',
                         "-c", 'permissions.benchmark-offline.network.enabled=false',
                         "-c", 'approval_policy="never"']
        else:
            switches += ["--dangerously-bypass-approvals-and-sandbox"]
        binary_mount, binary_target = _runtime_mount(self.agent.binary)
        node_mount, node_target = _node_mount()
        args = [node_target, binary_target, "exec", "--json", *switches,
                "-m", self.agent.model, "-c", f'model_reasoning_effort="{self.agent.reasoning_effort}"',
                "-C", "/workspace",
                "--output-last-message", "/workspace/last_message.txt", "-"]
        invocation = shlex.join(args) + " < /workspace/PROMPT.md"
        return AdapterRuntime(
            shell=self._wrapped(invocation, seconds),
            mounts=(binary_mount, node_mount,
                    Mount(private_home, "/home/benchmark/.codex", False)),
            environment=("CODEX_HOME=/home/benchmark/.codex",), audit_home=private_dir)

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        initialized = failed = completed = False
        session_id = None
        for row in _json_rows(task_dir / "session.jsonl"):
            if row.get("type") == "thread.started" and row.get("thread_id"):
                initialized = True
                session_id = row["thread_id"]
            elif row.get("type") == "turn.failed":
                failed = True
                completed = False
            elif row.get("type") == "turn.started":
                completed = False
            elif row.get("type") == "turn.completed":
                completed = True
        return AuditResult(initialized, failed, session_id, None, initialized,
                           completed and not failed)

    def finalize(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        source = private_dir / ".codex/auth.json"
        if source.is_file():
            _copy_file(source, self.config.private_root / self.config.trial_root.name / "auth_current/codex/auth.json")


def claude_weekly_quota_rejection(rows: list[dict], now: float) -> dict | None:
    """Extract an ordinary account-weekly rejection from the latest CLI event.

    ``now`` is the interrupted attempt's finish time. A disabled overage plan
    or an old rejection followed by an allowed event never authorizes resume.
    This parses server evidence only; it neither resets quota nor calls the CLI.
    """
    import datetime
    import math

    events = [row for row in rows if row.get('type') == 'rate_limit_event']
    if not events:
        return None
    latest = events[-1]
    info = latest.get('rate_limit_info')
    if not isinstance(info, dict):
        return None
    blocked = {'rejected', 'blocked', 'rate_limited'}
    kind = info.get('rateLimitType')
    if kind not in ('seven_day', 'five_hour') or info.get('status') not in blocked:
        return None
    windows = info.get('unifiedWindows') or {}
    if not isinstance(windows, dict):
        return None
    weekly = windows.get('seven_day') or {}
    if not isinstance(weekly, dict):
        return None
    if weekly and weekly.get('status') not in blocked:
        return None
    if kind != 'seven_day' and not weekly:
        return None

    def valid_reset(value):
        return type(value) in (int, float) and math.isfinite(value) and value > now

    reset = weekly.get('resetsAt') or (info.get('resetsAt') if kind == 'seven_day' else None)
    if not valid_reset(reset):
        return None
    resets = {'seven_day': float(reset)}
    five = windows.get('five_hour') or {}
    if not isinstance(five, dict):
        return None
    if five.get('status') in blocked:
        if not valid_reset(five.get('resetsAt')):
            return None
        resets['five_hour'] = float(five['resetsAt'])
    initialized = next((row.get('session_id') for row in reversed(rows)
                        if row.get('type') == 'system' and row.get('subtype') == 'init'), None)
    session = latest.get('session_id') or initialized
    if not isinstance(session, str) or not session or initialized and session != initialized:
        return None
    interruption = now
    stamp = latest.get('timestamp')
    if isinstance(stamp, str):
        try:
            parsed = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            if parsed.tzinfo is not None:
                interruption = min(now, parsed.timestamp())
        except ValueError:
            pass
    due = max(resets.values())
    return {'session_id': session, 'reset_epoch': due,
            'interruption_epoch': interruption, 'evidence': 'account_weekly_rejected',
            'event_id': latest.get('uuid') or str(due), 'quota_type': 'seven_day',
            'reason': 'confirmed_account_weekly_quota', 'blocked_windows': resets}


class ClaudeAdapter(Adapter):
    name = "claude"
    _allowed_env = {"ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"}

    def _provider_capabilities(self) -> dict[str, int] | None:
        capabilities = self.agent.options.get("provider_capabilities")
        if "provider_capabilities" not in self.agent.options:
            if self.agent.reasoning_effort == "auto":
                raise ValueError("automatic provider reasoning requires explicit provider capabilities")
            return None
        if not isinstance(capabilities, dict) or set(capabilities) != {"context_window", "response_window"}:
            raise ValueError("provider_capabilities requires context_window and response_window")
        if any(type(value) is not int or value <= 0 for value in capabilities.values()):
            raise ValueError("provider capability windows must be positive integers")
        if capabilities["response_window"] >= capabilities["context_window"]:
            raise ValueError("provider response window must be smaller than its context window")
        return capabilities

    def preflight(self) -> None:
        super().preflight()
        self._provider_capabilities()
        if self.agent.profile is None or not self.agent.profile.is_file():
            raise ValueError("Claude adapter requires agent.profile pointing to settings.json")
        credentials = self.agent.options.get("oauth_credentials")
        if credentials is not None:
            source = Path(credentials)
            if not source.is_absolute() or not source.is_file():
                raise ValueError("Claude oauth_credentials must point to an existing absolute file")
            if not json.loads(source.read_text()).get("claudeAiOauth", {}).get("refreshToken"):
                raise ValueError("Claude OAuth credentials lack a refresh token")

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        assert self.agent.profile is not None
        capabilities = self._provider_capabilities()
        host = json.loads(self.agent.profile.read_text())
        env = {key: value for key, value in host.get("env", {}).items() if key in self._allowed_env}
        if capabilities is not None:
            # These are explicitly declared API capabilities, not a trial token
            # budget. Never inherit response limits from an unrelated host profile.
            context = capabilities["context_window"]
            response = capabilities["response_window"]
            env.update(CLAUDE_CODE_MAX_CONTEXT_TOKENS=str(context),
                       CLAUDE_CODE_MAX_OUTPUT_TOKENS=str(response),
                       CLAUDE_CODE_AUTO_COMPACT_WINDOW=str(context - response))
        for key in ("ANTHROPIC_MODEL", "ANTHROPIC_REASONING_MODEL",
                    "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                    "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL"):
            env[key] = self.agent.model
        private_home = private_dir / ".claude"
        private_home.mkdir(parents=True, mode=0o700)
        credentials = self.agent.options.get("oauth_credentials")
        if credentials is not None:
            _copy_file(Path(credentials), private_home / ".credentials.json")
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        env["DISABLE_AUTOUPDATER"] = "1"
        (task_dir / "agent_home/.claude").mkdir(parents=True, mode=0o700)
        deny = []
        if not self.agent.skills.builtin:
            deny.append("Skill")
        if not self.agent.tools.web:
            deny += ["WebSearch", "WebFetch"]
        if not self.agent.tools.multi_agent:
            deny += ["Agent", "Task", "TeamCreate"]
        settings = private_home / "settings.json"
        settings_data = {
            "env": env,
            "disableBundledSkills": not self.agent.skills.builtin,
            "permissions": {"deny": deny},
            "hasCompletedOnboarding": True,
            "skipDangerousModePermissionPrompt": True,
        }
        if self.agent.reasoning_effort == "auto":
            # The provider generates its own reasoning; do not request Anthropic's
            # extended-thinking budget or send an unsupported effort setting.
            settings_data["alwaysThinkingEnabled"] = False
        settings.write_text(json.dumps(settings_data, indent=2) + "\n")
        settings.chmod(0o600)
        session = str(uuid.uuid4())
        binary_mount, binary_target = _runtime_mount(self.agent.binary)
        args = [binary_target, "-p", "$(< /workspace/PROMPT.md)",
                "--model", self.agent.model,
                "--session-id", session,
                "--dangerously-skip-permissions", "--strict-mcp-config", "--mcp-config",
                '{"mcpServers":{}}', "--setting-sources", "user",
                "--output-format", "stream-json", "--verbose"]
        if self.agent.reasoning_effort != "auto":
            args += ["--effort", self.agent.reasoning_effort]
        if deny:
            args += ["--disallowedTools", ",".join(deny)]
        if self.agent.tools.allowed:
            args += ["--tools", ",".join(self.agent.tools.allowed),
                     "--allowedTools", ",".join(self.agent.tools.allowed)]
        invocation = " ".join(shlex.quote(arg) if not arg.startswith("$(<") else '"' + arg + '"'
                              for arg in args)
        return AdapterRuntime(self._wrapped(invocation, seconds),
            (binary_mount,
             Mount(private_home, "/home/benchmark/.claude", False)),
            audit_home=private_dir)

    def finalize(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        credentials = self.agent.options.get("oauth_credentials")
        renewed = private_dir / ".claude/.credentials.json"
        if credentials is None or not renewed.is_file():
            return
        source = Path(credentials)
        # Tasks are serial. Carry an actual token rotation into the next fresh
        # home, without replacing a credential chain that was renewed later.
        current = json.loads(source.read_text()).get("claudeAiOauth", {})
        updated = json.loads(renewed.read_text()).get("claudeAiOauth", {})
        if updated.get("expiresAt", 0) > current.get("expiresAt", 0):
            _copy_file(renewed, source)

    def before_start(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        credentials = self.agent.options.get("oauth_credentials")
        if credentials is not None:
            # All workspaces may be prepared offline in advance. Refresh their
            # private credential copy only when each serial task actually starts.
            _copy_file(Path(credentials), private_dir / ".claude/.credentials.json")

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        initialized = failed = binding = completed = False
        session_id = None
        messages: dict[str, int] = {}
        for row in _json_rows(task_dir / "session.jsonl"):
            if row.get("type") == "system" and row.get("subtype") == "init":
                initialized = True
                session_id = row.get("session_id")
                binding = row.get("model") == self.agent.model
                skills = set(row.get("skills") or [])
                tools = set(row.get("tools") or [])
                if not self.agent.skills.builtin and skills:
                    binding = False
                if not self.agent.tools.web and tools & {"WebSearch", "WebFetch"}:
                    binding = False
                if not self.agent.tools.multi_agent and tools & {"Agent", "Task", "TeamCreate"}:
                    binding = False
            if row.get("type") == "result" and row.get("is_error"):
                failed = True
            if row.get("type") == "result":
                completed = (row.get("subtype") == "success" and row.get("is_error") is False)
            message = row.get("message")
            if row.get("type") == "assistant" and isinstance(message, dict):
                usage = message.get("usage", {})
                messages[str(message.get("id", len(messages)))] = sum(
                    int(usage.get(key) or 0) for key in
                    ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
        return AuditResult(initialized, failed, session_id,
                           sum(messages.values()) if messages else None, binding,
                           completed and not failed)


class ZcodeAdapter(Adapter):
    name = "zcode"

    def _selection(self) -> dict[str, Any]:
        provider = Path(self.agent.options["provider_config"]).expanduser()
        if not provider.is_absolute():
            provider = self.config.path.parent / provider
        try:
            selected = json.loads(provider.read_text())["config"]["defaultModelSelection"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as error:
            raise ValueError("ZCode provider configuration is unreadable") from error
        if not isinstance(selected, dict):
            raise ValueError("ZCode defaultModelSelection must be an object")
        return selected

    def preflight(self) -> None:
        super().preflight()
        provider = self.agent.options.get("provider_config")
        if not isinstance(provider, str):
            raise ValueError("ZCode adapter requires options.provider_config")
        path = Path(provider).expanduser()
        if not path.is_absolute():
            path = self.config.path.parent / path
        if not path.is_file():
            raise ValueError("ZCode adapter requires options.provider_config")
        selected = self._selection()
        if not isinstance(selected.get("providerId"), str) or not selected["providerId"]:
            raise ValueError("ZCode provider configuration has no providerId")
        if selected.get("modelId") != self.agent.model:
            raise ValueError("ZCode provider configuration selects a different model")
        options = selected.get("options") if isinstance(selected.get("options"), dict) else {}
        selected_effort = (options.get("reasoningLevel") or options.get("effort") or
                           selected.get("reasoningLevel") or selected.get("effort"))
        if selected_effort and selected_effort != self.agent.reasoning_effort:
            raise ValueError("ZCode provider configuration selects a different reasoning effort")
        if not selected_effort:
            raise ValueError("ZCode provider configuration does not prove the reasoning effort")
        runtime_root = self.agent.options.get("runtime_root")
        if runtime_root is not None:
            if not isinstance(runtime_root, str):
                raise ValueError("ZCode options.runtime_root must be a path string")
            root = Path(runtime_root).expanduser()
            if not root.is_absolute():
                root = self.config.path.parent / root
            root = root.resolve()
            if not self.agent.binary.is_relative_to(root):
                raise ValueError("ZCode binary must be inside options.runtime_root")

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        config = task_dir / "agent_home/.zcode/cli/config.json"
        config.parent.mkdir(parents=True, mode=0o700)
        config.write_text(json.dumps({"features": {"skill": self.agent.skills.builtin,
                                                    "subagent": self.agent.tools.multi_agent,
                                                    "mcp": False},
                                      "skills": {"enabled": self.agent.skills.builtin, "roots": []}},
                                     indent=2) + "\n")
        provider = Path(self.agent.options["provider_config"]).expanduser()
        if not provider.is_absolute():
            provider = self.config.path.parent / provider
        provider = provider.resolve()
        runtime_root_value = self.agent.options.get("runtime_root")
        runtime_root = (Path(runtime_root_value).expanduser()
                        if runtime_root_value else _runtime_root(self.agent.binary))
        if not runtime_root.is_absolute():
            runtime_root = self.config.path.parent / runtime_root
        runtime_root = runtime_root.resolve()
        binary_mount, binary_target = _runtime_mount(
            self.agent.binary, "/opt/zcode-runtime", runtime_root)
        node_mount, node_target = _node_mount()
        selected = self._selection()
        model_selector = selected["providerId"] + "/" + selected["modelId"]
        denied = []
        if not self.agent.tools.multi_agent:
            denied += ["task", "delegate"]
        if not self.agent.tools.web:
            denied += ["websearch", "webfetch"]
        args = [node_target, binary_target,
                "--prompt", "$(< /workspace/PROMPT.md)",
                "--cwd", "/workspace", "--mode", "yolo", "--model", model_selector,
                "--json", "--no-color"]
        if denied:
            args += ["--disallowed-tools", ",".join(denied)]
        invocation = " ".join(shlex.quote(arg) if not arg.startswith("$(<") else '"' + arg + '"'
                              for arg in args)
        return AdapterRuntime(self._wrapped(invocation, seconds),
            (binary_mount, node_mount,
             Mount(provider, "/run/credentials/zcode-provider.json")),
            ("USERPROFILE=/home/benchmark", "ZCODE_DATA_BASE_DIR=/home/benchmark",
             "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE=/run/credentials/zcode-provider.json"),
            task_dir / "agent_home")

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        initialized = failed = False
        binding: bool | None = None
        session_id = None
        tokens = None
        selected = self._selection()
        for row in _json_rows(task_dir / "session.jsonl"):
            if row.get("sessionId"):
                initialized = True
                session_id = row["sessionId"]
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            projection = row.get("projection") if isinstance(row.get("projection"), dict) else {}
            if row.get("type") == "turn.started":
                intent = payload.get("intent") if isinstance(payload.get("intent"), dict) else {}
                active = (intent.get("modelSelection")
                          if isinstance(intent.get("modelSelection"), dict) else {})
                active_options = (active.get("options")
                                  if isinstance(active.get("options"), dict) else {})
                active_effort = active_options.get("reasoningLevel") or active_options.get("effort")
                matches = (active.get("providerId") == selected.get("providerId") and
                           active.get("modelId") == self.agent.model and
                           active_effort == self.agent.reasoning_effort)
                binding = matches if binding is None else binding and matches
            usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
            total = usage.get("totalTokens") or projection.get("totalTokenCount")
            if isinstance(total, (int, float)):
                tokens = max(tokens or 0, int(total))
            if row.get("type") == "turn.failed" or projection.get("status") == "failed":
                failed = True
        return AuditResult(initialized, failed, session_id, tokens, binding is True)


class AntigravityAdapter(Adapter):
    name = "antigravity"
    agent_name = "benchmark-local"
    token_name = "antigravity-oauth-token"
    tools = ("view_file", "list_dir", "find_by_name", "grep_search", "write_to_file",
             "replace_file_content", "multi_replace_file_content", "run_command",
             "command_status", "send_command_input")

    def preflight(self) -> None:
        super().preflight()
        if self.agent.tools.web or self.agent.tools.multi_agent:
            raise ValueError("Antigravity requires offline tools and no delegation")
        if self.agent.reasoning_effort not in {"low", "medium", "high", "xhigh", "max"} or \
                not self.agent.model.endswith("-" + self.agent.reasoning_effort):
            raise ValueError("pin an Antigravity model ID that includes its reasoning effort")
        profile = self.agent.profile
        if profile is None or not profile.is_file() or profile.stat().st_mode & 0o077:
            raise ValueError("Antigravity requires a private OAuth token file")
        if profile.is_relative_to(self.config.trial_root) or profile.is_relative_to(self.config.repo_root):
            raise ValueError("Antigravity OAuth token must be outside trial and repository")

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        gemini = private_dir / "gemini"
        cli = gemini / "antigravity-cli"
        agents = gemini / "config/agents"
        cli.mkdir(parents=True, mode=0o700)
        agents.mkdir(parents=True, mode=0o700)
        agent = {"name": self.agent_name, "description": "Local workspace editing and offline terminal tools.",
                 "mainAgent": True, "subagent": False, "model": "inherit",
                 "commandExecutionPolicy": "sandbox", "tools": list(self.tools)}
        # JSON is valid YAML frontmatter and avoids escaping path or tool strings.
        (agents / (self.agent_name + ".md")).write_text("---\n" + json.dumps(agent) + "\n---\n")
        tool_roots = [m.target for m in self.config.readonly_mounts
                      if m.target.startswith(("/home/", "/data/", "/opt/"))]
        tool_roots += ["/opt/benchmark_eda", "/opt/t08_eda", "/usr/share/yosys"]
        settings = {
            "agentMode": "accept-edits", "enableTerminalSandbox": True,
            "toolPermission": "proceed-in-sandbox", "allowNonWorkspaceAccess": False,
            "artifactReviewPolicy": "always-proceed",
            "permissions": {
                "deny": ["read_url(*)", "execute_url(*)", "download_url(*)", "mcp(*)",
                         "read_file(/home/benchmark/.gemini)", "write_file(/home/benchmark/.gemini)"],
                "allow": [f"read_file({path})" for path in tool_roots],
            },
        }
        (cli / "settings.json").write_text(json.dumps(settings) + "\n")
        invocation = shlex.join(["/opt/agent/agy", "--model", self.agent.model,
                                 "--agent", self.agent_name, "--mode", "accept-edits", "--sandbox",
                                 "--disable-slash-commands", "--output-format", "stream-json", "--print"])
        invocation += ' "$(cat /workspace/PROMPT.md)"'
        return AdapterRuntime(
            self._wrapped(invocation, seconds),
            (Mount(self.agent.binary, "/opt/agent/agy"), Mount(gemini, "/home/benchmark/.gemini", False)),
            ("AGY_CLI_DISABLE_AUTO_UPDATE=1",), cli,
        )

    def before_start(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        _copy_file(self.agent.profile, runtime.audit_home / self.token_name)

    def finalize(self, task_dir: Path, private_dir: Path, runtime: AdapterRuntime) -> None:
        token = runtime.audit_home / self.token_name
        if token.is_file() and token.read_bytes() != self.agent.profile.read_bytes():
            updated = self.agent.profile.with_suffix(".new")
            _copy_file(token, updated)
            updated.replace(self.agent.profile)

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        rows = _json_rows(task_dir / "session.jsonl")
        init_row = next((row for row in rows if row.get("event") == "init"), {})
        initial = init_row.get("init", {})
        result = next((row["result"] for row in reversed(rows)
                       if row.get("event") == "result" and isinstance(row.get("result"), dict)), {})
        usage = result.get("usage", {}).get("total_tokens")
        binding = (initial.get("model") == self.agent.model
                   and initial.get("agent") == self.agent_name
                   and initial.get("permission_mode") == "proceed-in-sandbox"
                   and initial.get("cwd") == "/workspace")
        return AuditResult(bool(initial), bool(result and result.get("status") != "SUCCESS"),
                           result.get("conversation_id") or init_row.get("conversation_id"),
                           usage if type(usage) is int and usage > 0 else None,
                           binding, result.get("status") == "SUCCESS")


class MCodeAdapter(Adapter):
    name = "mcode"
    requires_completion_event = True
    tools = {"read", "write", "edit", "bash", "grep", "glob"}
    efforts = ("low", "medium", "high", "xhigh", "max")

    def _settings(self) -> dict:
        agent = self.agent
        provider = agent.options.get("provider")
        if not isinstance(provider, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", provider):
            raise ValueError("mcode requires a provider ID")
        if agent.skills.builtin or agent.tools.web or agent.tools.multi_agent:
            raise ValueError("mcode requires the minimal tool and Skill policy")
        if agent.reasoning_effort not in self.efforts:
            raise ValueError("unsupported mcode reasoning effort")
        if agent.options.get("thinking", "native") != "native":
            raise ValueError("direct mcode uses native thinking; remove the thinking override")
        profile = agent.profile
        if not profile or not profile.is_file() or any(profile.is_relative_to(root) for root in (
                self.config.repo_root, self.config.trial_root, _runtime_root(agent.binary),
                *(mount.source for mount in self.config.readonly_mounts))):
            raise ValueError("mcode requires a private provider profile outside mounted paths")
        try:
            data = yaml.safe_load(profile.read_text())
            if "custom_provider" in data:
                entry = data["custom_provider"][provider]
                api = entry["api"]
                base, key = entry["options"]["baseURL"], entry["options"]["apiKey"]
            else:
                env = data["env"]
                api, base = "anthropic-messages", env["ANTHROPIC_BASE_URL"]
                key = env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN")
            url = urlsplit(base)
            if (api not in ("anthropic-messages", "openai-completions") or url.scheme != "https"
                    or not url.hostname or url.username is not None or url.query or url.fragment
                    or base.rstrip("/") != agent.options.get("base_url", base).rstrip("/")
                    or not isinstance(key, str) or not key.strip()):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError, yaml.YAMLError):
            raise ValueError("invalid mcode provider profile or endpoint mismatch") from None

        # Import only the selected endpoint and credential, never user tools or Skills.
        minimal = agent.binary.parent / "configs/data-minimal.yaml"
        if not minimal.is_file():
            raise ValueError("mcode requires its bundled configs/data-minimal.yaml")
        config = yaml.safe_load(minimal.read_text())
        default = config["agents"]["default"]
        if (set(default["tools"]) != self.tools or default["skills"] or default["builtinTools"]
                or config["skills"]["external"]["enabled"] or any(default["features"].values())):
            raise ValueError("unexpected tools or Skills in mcode minimal profile")
        config.update(defaultModel=f"custom_provider:{provider}/{agent.model}", logLevel="error",
                      dataContribution={"enabled": False}, custom_provider={provider: {
                          "name": provider, "kind": "custom", "enabled": True, "api": api,
                          "options": {"baseURL": base, "authMode": "api-key", "apiKey": key},
                          "models": {agent.model: {"reasoning": True, "thinking": {"effortOptions": list(self.efforts)},
                                                   "thinking_config": {"mode": "switchable", "default_value": "true"}}}
                      }})
        return config

    def preflight(self) -> None:
        super().preflight()
        self._settings()
        _node_mount()

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        settings = self._settings()
        home = private_dir / "mcode"
        home.mkdir(mode=0o700)
        path = home / "config.yaml"
        path.write_text(yaml.safe_dump(settings, sort_keys=False))
        path.chmod(0o600)
        package, binary = _runtime_mount(self.agent.binary, "/opt/mcode")
        node, node_path = _node_mount()
        command = shlex.join([node_path, binary, "exec", "--config", "/home/benchmark/mcode/config.yaml",
                              "--cwd", "/workspace", "--model", settings["defaultModel"],
                              "--effort", self.agent.reasoning_effort, "--no-ptc", "--permission", "full",
                              "--output-format", "stream-json", "--input", "-"])
        return AdapterRuntime(self._wrapped(command + " < /workspace/PROMPT.md", seconds),
                              (package, node, Mount(home, "/home/benchmark/mcode", False)),
                              ("MINIMAX_DATA_DIR=/home/benchmark/mcode", "XDG_CONFIG_HOME=/home/benchmark/.config",
                               "XDG_CACHE_HOME=/home/benchmark/.cache", "XDG_DATA_HOME=/home/benchmark/.local/share"),
                              home)

    @staticmethod
    def _live_usage(home: Path, session: str, turn: str) -> dict:
        # mcode emits the total only at completion. Read its own per-turn counters
        # during development and after a deadline, without opening the DB for writes.
        db = home / "v2/sqlite/runtime-state.sqlite"
        if not db.is_file() or not db.resolve().is_relative_to(home):
            return {}
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as connection:
                return dict(connection.execute("""
                    SELECT model, SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens)
                    FROM local_runtime_token_usage WHERE session_id=? AND turn_id=? GROUP BY model
                """, (session, turn)))
        except sqlite3.Error:
            return {}

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        log = task_dir / "session.jsonl"
        if not log.is_file():
            return AuditResult(False, False, None, None, False)
        # Large stream-json transcripts contain many deltas. Consume each line once.
        info = log.stat()
        key = (log, info.st_ino)
        if getattr(self, "_log_key", None) != key or info.st_size < self._offset:
            self._log_key, self._offset = key, 0
            self._session = self._turn = self._total = None
            self._invalid = self._completed = self._bound = False
        provider = "custom_provider:" + self.agent.options["provider"]
        with log.open("rb") as stream:
            stream.seek(self._offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                self._offset += len(line)
                if not any(tag in line for tag in (b'"exec.started"', b'"exec.completed"', b'"model.replaced"')):
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if row.get("type") == "exec.started":
                    self._invalid |= self._session is not None
                    self._session, self._turn = row.get("sessionId"), row.get("turnId")
                    self._invalid |= not all(isinstance(v, str) and v for v in (self._session, self._turn))
                elif row.get("type") == "model.replaced":
                    self._invalid = True
                elif row.get("type") == "exec.completed":
                    result = row.get("result")
                    if not isinstance(result, dict):
                        self._invalid = True
                        continue
                    model = result.get("model")
                    self._invalid |= (self._bound or not isinstance(model, dict)
                                      or model.get("providerId") != provider or model.get("modelId") != self.agent.model
                                      or bool(result.get("modelReplacement")) or not self._session
                                      or row.get("sessionId") != self._session or row.get("turnId") != self._turn)
                    self._bound = True
                    self._completed = result.get("status") == "succeeded"
                    usage = result.get("usage") or {}
                    total = usage.get("totalTokens") if isinstance(usage, dict) else None
                    if type(total) is int and total >= 0 and result.get("usageTotalIncludesCacheRead") is True:
                        self._total = total
        total, bound = self._total, self._bound
        if total is None and not self._invalid and self._session and self._turn and runtime.audit_home:
            usage = self._live_usage(runtime.audit_home, self._session, self._turn)
            if usage:
                selector = provider + "/" + self.agent.model
                self._invalid |= set(usage) != {selector}
                bound, total = True, usage.get(selector)
        failed = self._invalid or (self._bound and not self._completed)
        return AuditResult(bool(self._session), failed, self._session, total,
                           bound and not self._invalid, self._completed and not failed)


class FakeAdapter(Adapter):
    """Test adapter; its executable receives model, effort and prompt path."""
    name = "fake"

    def prepare(self, task_dir: Path, private_dir: Path, seconds: int) -> AdapterRuntime:
        binary_mount, target = _runtime_mount(self.agent.binary)
        args = [target, "--model", self.agent.model, "--effort",
                self.agent.reasoning_effort, "--prompt", "/workspace/PROMPT.md"]
        return AdapterRuntime(self._wrapped(shlex.join(args), seconds),
                              (binary_mount,))

    def audit(self, task_dir: Path, runtime: AdapterRuntime) -> AuditResult:
        rows = _json_rows(task_dir / "session.jsonl")
        initialized = any(row.get("type") == "init" for row in rows)
        binding = any(row.get("type") == "init" and row.get("model") == self.agent.model and
                      row.get("effort") == self.agent.reasoning_effort for row in rows)
        failed = any(row.get("type") == "error" for row in rows)
        session_id = next((row.get("session_id") for row in rows if row.get("session_id")), None)
        tokens = sum(int(row.get("tokens", 0)) for row in rows if row.get("type") == "usage") or None
        return AuditResult(initialized, failed, session_id, tokens, binding)


ADAPTER_TYPES = {
    "mcode": MCodeAdapter,
    "kimi": KimiAdapter,
    "codex": CodexAdapter,
    "claude": ClaudeAdapter,
    "zcode": ZcodeAdapter,
    "antigravity": AntigravityAdapter,
    "fake": FakeAdapter,
}


def configure_local_cli(agent: dict, adapter: str) -> None:
    """Only infer executable locations. Do not inspect or replicate account data."""
    command = "agy" if adapter == "antigravity" else adapter
    binary = shutil.which(command)
    agent["binary"] = str(Path(binary).resolve()) if binary else f"/path/to/{command}"
    if adapter == "kimi":
        return
    agent.update(adapter=adapter, model=None, reasoning_effort="high")
    agent.pop("model_alias")
    agent["skills"]["builtin"] = False
    agent["tools"]["allowed"] = []
    agent["profile"] = {"codex": "~/.codex", "claude": "~/.claude/settings.json",
                        "antigravity": "/path/to/oauth-file", "mcode": "/path/to/provider.yaml",
                        "zcode": None}[adapter]
    if adapter == "zcode":
        agent["options"] = {"provider_config": "/path/to/provider.json"}
    elif adapter == "mcode":
        agent["options"] = {"provider": None}
    elif adapter == "codex":
        agent["options"] = {"network_access": False}


def make_adapter(config: RunnerConfig) -> Adapter:
    return ADAPTER_TYPES[config.agent.adapter](config)
