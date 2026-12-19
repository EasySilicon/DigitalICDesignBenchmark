"""Construct the isolated candidate container without hidden policy limits."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from .adapters import AdapterRuntime, Mount
from .config import MountConfig, RunnerConfig


FORBIDDEN_CANDIDATE_LIMITS = (
    "--max-budget-usd", "--max-tokens", "--max-output-tokens", "--max-turns",
    "CLAUDE_CODE_MAX_OUTPUT_TOKENS", "TOKEN_BUDGET", "TOKEN_LIMIT",
)
FORBIDDEN_TARGETS = ("/judge", "/grader", "/reference-rtl")
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
              "all_proxy", "NO_PROXY", "no_proxy")


def validate_candidate_shell(shell: str) -> None:
    for token in FORBIDDEN_CANDIDATE_LIMITS:
        if token.lower() in shell.lower():
            raise ValueError(f"unapproved candidate limit in launch command: {token}")


def _mount_arg(mount: Mount) -> str:
    suffix = ":ro" if mount.readonly else ""
    return f"{mount.source}:{mount.target}{suffix}"


def _safe_target(target: str, *, adapter: bool = False) -> None:
    if target in ("/", "/workspace", "/home/benchmark", "/tmp") or any(
            target.startswith(base + "/") for base in ("/workspace", "/tmp")) or (
            not adapter and target.startswith("/home/benchmark/")) or any(
            target == forbidden or target.startswith(forbidden + "/") for forbidden in FORBIDDEN_TARGETS):
        raise ValueError(f"unsafe configured mount target: {target}")


def _verify_mount(mount: Mount) -> None:
    if not mount.source.exists():
        raise ValueError(f"mount source is missing: {mount.source}")
    if not mount.target.startswith("/"):
        raise ValueError(f"mount target is not absolute: {mount.target}")
    if any(mount.target == forbidden or mount.target.startswith(forbidden + "/")
           for forbidden in FORBIDDEN_TARGETS):
        raise ValueError(f"private judge/reference mount is forbidden: {mount.target}")


@dataclass(frozen=True)
class DeliveryConfig:
    """Standalone replay has no model, CLI credentials or candidate network."""
    image: str
    tool_path: str
    readonly_mounts: tuple[MountConfig, ...]
    protected_roots: tuple[Path, ...]


def docker_command(config: RunnerConfig | DeliveryConfig, task_dir: Path, runtime: AdapterRuntime,
                   container: str, *, cpus: int, memory_gib: int, offline: bool = False) -> list[str]:
    validate_candidate_shell(runtime.shell)
    if isinstance(config, DeliveryConfig):
        offline = True
        roots = config.protected_roots
    else:
        roots = (config.trial_root, config.repo_root, config.private_root)
    workspace = task_dir / "workspace"
    home = task_dir / "agent_home"
    empty_skills = task_dir / "empty_skills"
    temporary = task_dir / "tmp"
    for path in (workspace, home, empty_skills, temporary):
        if not path.is_dir():
            raise ValueError(f"candidate directory is missing: {path}")
    command = [
        "docker", "run", "--name", container, "--network", "none" if offline else "host",
        "--user", f"{os.getuid()}:{os.getgid()}", "--cpus", str(cpus),
        "--memory", f"{memory_gib}g", "--memory-swap", "-1",
        "--security-opt", "no-new-privileges", "--read-only",
    ]
    if not offline and config.agent.adapter == "antigravity":
        # On the Ubuntu host the CLI creates nested user, mount, PID and
        # network namespaces. The outer container still drops all capabilities.
        command += ["--cap-drop", "ALL", "--security-opt", "apparmor=linux-sandbox",
                    "--security-opt", "seccomp=unconfined", "--security-opt", "systempaths=unconfined"]
    for key in (() if offline else PROXY_KEYS):
        value = key
        if config.proxy_url is not None:
            value += "=" + ("localhost,127.0.0.1,::1" if key.lower() == "no_proxy"
                            else config.proxy_url)
        command += ["-e", value]
    command += ["-e", "HOME=/home/benchmark", "-e", f"PATH={config.tool_path}",
                "-e", "LANG=C.UTF-8", "-e", "LC_ALL=C.UTF-8", "-e", "CI=1"]
    base_mounts = [
        Mount(workspace, "/workspace", False), Mount(home, "/home/benchmark", False),
        Mount(empty_skills, "/empty_skills"), Mount(temporary, "/tmp", False),
    ]
    public_eda = task_dir / "public_eda"
    if public_eda.is_dir():
        destination = "/opt/benchmark_eda" if (public_eda / "task.json").is_file() else "/opt/t08_eda"
        base_mounts.append(Mount(public_eda, destination))
    configured = []
    for item in config.readonly_mounts:
        _safe_target(item.target)
        configured.append(Mount(item.source, item.target))
    for mount in configured:
        source = mount.source.resolve()
        if any(root.is_relative_to(source) for root in roots):
            raise ValueError(f"configured mount exposes an ancestor of private state, trial, or repository: {source}")
    for mount in runtime.mounts:
        _safe_target(mount.target, adapter=True)
        source = mount.source.resolve()
        if any(root.is_relative_to(source) for root in roots):
            raise ValueError(f"adapter mount exposes an ancestor of private state, trial, or repository: {source}")
    all_mounts = [*base_mounts, *configured, *runtime.mounts]
    seen_targets: set[str] = set()
    for mount in all_mounts:
        _verify_mount(mount)
        # Nested mounts are intentional for CLI credentials; exact duplicates are not.
        if mount.target in seen_targets:
            raise ValueError(f"duplicate mount target: {mount.target}")
        seen_targets.add(mount.target)
        command += ["-v", _mount_arg(mount)]
    # A mounted Verilator may have been built with ccache on the host.
    # An empty OBJCACHE lets verilated.mk look for it on the container PATH.
    if not any(value.startswith("OBJCACHE=") for value in runtime.environment):
        command += ["-e", "OBJCACHE="]
    for value in runtime.environment:
        if "=" not in value or value.split("=", 1)[0] in {"HOME", "PATH"}:
            raise ValueError(f"invalid adapter environment entry: {value}")
        command += ["-e", value]
    command += ["-w", "/workspace", config.image, "bash", "-c", runtime.shell]
    return command
