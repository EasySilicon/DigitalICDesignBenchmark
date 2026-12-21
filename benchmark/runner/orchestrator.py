"""Suite-level orchestration with isolated development and grading workers."""

from __future__ import annotations

import datetime as dt
import fcntl
from functools import cached_property, partial
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any, Callable

import yaml

from .adapters import TASK_TIMEOUT_GRACE_SECONDS, AdapterRuntime, AuditResult, make_adapter
from .config import RunnerConfig
from .container import docker_command
from .grade_job import DELIVERY_ATTRIBUTION_PENDING, is_final_report, reusable_grade_report
from .pipeline import DevelopmentGradingPipeline


SNAPSHOT_DIRS = ("benchmark", "evaluator", "env", "vendor")
DISK_SAMPLE_SECONDS = 10


def utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + str(uuid.uuid4()))
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def inventory(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): digest_bytes(path.read_bytes())
            for path in sorted(root.rglob("*"))
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"}


def disk_limit_bytes(hardware: dict[str, Any]) -> int:
    # Trials frozen before the GB policy store their allowance in binary GiB.
    if ("disk_gb" in hardware) == ("disk_gib" in hardware):
        raise ValueError("specify exactly one disk limit in GB or GiB")
    key, unit = ("disk_gb", 10**9) if "disk_gb" in hardware else ("disk_gib", 2**30)
    if type(hardware[key]) is not int or hardware[key] <= 0:
        raise ValueError(f"invalid benchmark hardware limit: {key}")
    return hardware[key] * unit


def disk_usage(root: Path) -> int:
    total = 0
    for directory, _, names in os.walk(root):
        for name in names:
            try:
                total += (Path(directory) / name).lstat().st_size
            except FileNotFoundError:
                pass
    return total


def grade_job_phase(output: Path) -> str | None:
    try:
        status = json.loads((output / "job_status.json").read_text())
    except (OSError, ValueError):
        return None
    phase = status.get("phase") if isinstance(status, dict) else None
    return phase if isinstance(phase, str) else None


class SuiteRunner:
    def __init__(self, config: RunnerConfig):
        self.config = config
        self.root = config.trial_root
        self.frozen = self.root / "frozen/ic_bcmk"
        self.task_language = config.task_language
        self.adapter = make_adapter(config)
        self._event_lock = threading.RLock()
        self._state: dict[str, dict[str, Any] | None] = {"development": None, "grading": None}
        self.manifest: dict[str, Any] | None = None
        self.tasks: tuple[dict[str, Any], ...] = ()

    def event(self, kind: str, **fields: Any) -> None:
        row = {"utc": utc(), "event": kind, **fields}
        with self._event_lock:
            print(json.dumps(row, ensure_ascii=False), flush=True)
            with (self.root / "events.jsonl").open("a") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            if kind.startswith(("AGENT_", "DEVELOPMENT_")):
                self._state["development"] = row
                atomic_json(self.root / "development_status.json", row)
            elif kind.startswith(("GRADE_", "GRADING_")):
                self._state["grading"] = row
                atomic_json(self.root / "grading_status.json", row)
            atomic_json(self.root / "status.json", {
                "utc": utc(), "event": "PIPELINE_RUNNING",
                "development": self._state["development"],
                "grading": self._state["grading"], "last_event": row,
            })

    def _freeze(self) -> None:
        if self.frozen.exists():
            return
        self.frozen.parent.mkdir(parents=True, exist_ok=True)
        # A failed copy must not look like a complete snapshot on the next preflight.
        with tempfile.TemporaryDirectory(dir=self.frozen.parent) as staging:
            snapshot = Path(staging) / "ic_bcmk"
            for name in SNAPSHOT_DIRS:
                source = self.config.repo_root / name
                if not source.is_dir():
                    raise ValueError(f"repository snapshot source is missing: {source}")
                shutil.copytree(source, snapshot / name,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            snapshot.rename(self.frozen)

    def initialize(self, *, check_environment: bool = False) -> None:
        if self.root.exists() and not self.root.is_dir():
            raise ValueError(f"trial_root is not a directory: {self.root}")
        self.root.mkdir(parents=True, exist_ok=True)
        self._freeze()
        manifest = yaml.safe_load((self.frozen / "benchmark/manifest.yaml").read_text())
        if manifest.get("token_usage_policy") != "record_only":
            raise ValueError("official runner requires record-only token accounting")
        hardware = manifest.get("hardware_limit", {})
        for key in ("vcpu", "ram_gib"):
            if type(hardware.get(key)) is not int or hardware[key] <= 0:
                raise ValueError(f"invalid benchmark hardware limit: {key}")
        disk_limit_bytes(hardware)
        by_id = {task["id"]: task for task in manifest.get("tasks", [])}
        order = self.config.task_order or tuple(by_id)
        if any(task not in by_id for task in order):
            raise ValueError("task_order contains a task absent from the benchmark manifest")
        self.manifest = manifest
        self.tasks = tuple(by_id[task] for task in order)
        run_manifest = self.root / "run_manifest.json"
        config_sha = digest_bytes(self.config.path.read_bytes())
        frozen_inventory = inventory(self.frozen)
        frozen_sha = digest_bytes(json.dumps(frozen_inventory, sort_keys=True,
                                             separators=(",", ":")).encode())
        if run_manifest.is_file():
            existing = json.loads(run_manifest.read_text())
            if existing.get("config_sha256") != config_sha or existing.get("frozen_sha256") != frozen_sha:
                raise ValueError("trial configuration or frozen inputs changed after launch")
            # A config without task_language used to default to the original language.
            self.task_language = existing.get("task_language", "original")
            if self.task_language not in ("original", "en"):
                raise ValueError("invalid task language in trial manifest")
        elif self.config.temporary_private and self.config.private_root.exists():
            raise ValueError("temporary CLI state exists without a trial manifest. Choose a new trial name")
        if check_environment:
            # Bind a new configuration only after its local dependencies pass.
            self.preflight()
        if not run_manifest.is_file():
            try:
                commit = subprocess.check_output(
                    ["git", "-C", str(self.config.repo_root), "rev-parse", "HEAD"],
                    text=True, stderr=subprocess.DEVNULL).strip()
                dirty = bool(subprocess.check_output(
                    ["git", "-C", str(self.config.repo_root), "status", "--porcelain"],
                    text=True, stderr=subprocess.DEVNULL).strip())
            except (OSError, subprocess.CalledProcessError):
                commit, dirty = None, None
            atomic_json(self.root / "snapshot_inventory.json", frozen_inventory)
            atomic_json(run_manifest, {
                "schema_version": 1, "suite_id": manifest.get("suite_id"),
                "model": self.config.agent.model,
                "reasoning_effort": self.config.agent.reasoning_effort,
                "task_language": self.task_language,
                "proxy_url": self.config.proxy_url,
                "adapter": self.config.agent.adapter,
                "agent_binary": str(self.config.agent.binary),
                "agent_binary_sha256": digest_bytes(self.config.agent.binary.read_bytes())
                    if self.config.agent.binary.is_file() else None,
                "skills": self.config.agent.skills.__dict__,
                "tools": {"web": self.config.agent.tools.web,
                          "multi_agent": self.config.agent.tools.multi_agent,
                          "allowed": list(self.config.agent.tools.allowed)},
                "token_usage_policy": "record_only", "token_stop_enabled": False,
                "task_order": list(order), "hardware_limit": hardware,
                "config_sha256": config_sha, "frozen_sha256": frozen_sha,
                "source_commit": commit, "source_worktree_dirty": dirty,
                "started_utc": utc(),
            })

    def preflight(self) -> None:
        assert self.manifest is not None
        self.adapter.preflight()
        if not self.config.grader.command:
            if not (self.frozen / "evaluator/grade.py").is_file():
                raise ValueError("built-in grading requires evaluator/grade.py in the trial snapshot")
            if not self.config.orfs_root:
                raise ValueError("built-in PPA grading requires orfs_root")
            compiler = self.config.grader.t10_compiler_root
            if compiler and any(task["id"] == "T10" for task in self.tasks):
                if not os.access(compiler / "bin/verilator", os.X_OK):
                    raise ValueError("grader.t10_compiler_root lacks an executable bin/verilator")
        if not self.config.orfs_root and any(task["id"] in ("T08", "T09", "T10") for task in self.tasks):
            raise ValueError("T08/T09/T10 require orfs_root for the public EDA kit")
        if self.config.orfs_root is not None and not (self.config.orfs_root / "flow/Makefile").is_file():
            raise ValueError("orfs_root does not contain flow/Makefile")
        for mount in self.config.readonly_mounts:
            if not mount.source.exists():
                raise ValueError(f"configured tool mount is missing: {mount.source}")
            if mount.source == self.config.repo_root or mount.source.is_relative_to(self.config.repo_root):
                raise ValueError("the host repository must never be mounted into a candidate container")
        if not self.config.grader.lock.parent.exists():
            self.config.grader.lock.parent.mkdir(parents=True, exist_ok=True)

    def _check_temporary_root(self) -> None:
        root = self.config.private_root
        info = root.lstat()
        if (root.is_symlink() or not root.is_dir() or (root / self.root.name).is_symlink()
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError(f"unsafe temporary CLI directory: {root}")

    def _discard_temporary_state(self, task_id: str) -> None:
        root = self.config.private_root
        if not self.config.temporary_private or not root.exists():
            return
        self._check_temporary_root()
        directory = root / self.root.name / task_id
        if directory.exists():
            shutil.rmtree(directory)
        if all((self.root / "tasks" / t["id"] / "agent_result.json").is_file() for t in self.tasks):
            # The final task has handed off its submission. Drop the authentication chain too.
            shutil.rmtree(root)

    def _prepare_task(self, task: dict[str, Any]) -> tuple[Path, AdapterRuntime]:
        task_id = task["id"]
        directory = self.root / "tasks" / task_id
        runtime_path = directory / "adapter_runtime.json"
        if directory.exists():
            if not runtime_path.is_file():
                clock = directory / "workspace/TRIAL_CLOCK.json"
                session = directory / "session.jsonl"
                if clock.exists() or (session.exists() and session.stat().st_size):
                    raise RuntimeError(f"{task_id} has an unclassified started attempt; refusing to replace it")
                archive = self.root / "infrastructure_failures" / f"{task_id}-{uuid.uuid4().hex[:8]}"
                archive.parent.mkdir(parents=True, exist_ok=True)
                directory.rename(archive)
                self.event("PRESTART_ATTEMPT_ARCHIVED", task=task_id, archive=str(archive))
            else:
                raw = json.loads(runtime_path.read_text())
                from .adapters import Mount
                mounts = tuple(Mount(Path(item["source"]), item["target"], item["readonly"])
                               for item in raw.get("mounts", []))
                runtime = AdapterRuntime(raw["shell"], mounts, tuple(raw.get("environment", [])),
                                         Path(raw["audit_home"]) if raw.get("audit_home") else None)
                # Mounts are reconstructed by prepare only for a fresh launch. Existing
                # attempts recover from their recorded docker command/manifest instead.
                return directory, runtime
        directory.mkdir(parents=True)
        for name in ("agent_home", "empty_skills", "tmp"):
            (directory / name).mkdir(mode=0o700)
        preparer = self.frozen / "benchmark/runner/prepare_trial.py"
        if not preparer.is_file():  # Frozen trials created before the runner package move.
            preparer = self.frozen / "benchmark/prepare_trial.py"
        command = [sys.executable, str(preparer),
                   task_id, str(directory / "workspace"), "--language", self.task_language]
        if task_id in ("T08", "T09", "T10"):
            assert self.config.orfs_root is not None
            command += ["--orfs-root", str(self.config.orfs_root)]
        subprocess.run(command, cwd=self.frozen, check=True,
                       env=os.environ | {"PYTHONPATH": str(self.frozen)},
                       stdout=subprocess.DEVNULL)
        policy = self.config.agent.skills
        if policy.builtin:
            # The stock contract predates CLI-bundled Skills. Explicit trial
            # policy permits only bundled Skills; never import host guidance.
            for path in (directory / "workspace/PROMPT.md", directory / "workspace/benchmark/README.md"):
                content = path.read_text()
                content = content.replace(
                    "No Skills are supplied: do not discover, load, create as guidance, or install\nSkills.",
                    "Only official CLI-bundled Skills may be used. Do not discover, load, create\nas guidance, or install user or external Skills.")
                content = content.replace(
                    "No Agent Skills are supplied. Do not discover, load or install Skills.",
                    "Only official CLI-bundled Skills may be used. Do not discover, load or install user or external Skills.")
                path.write_text(content)
        with (directory / "workspace/PROMPT.md").open("a") as stream:
            stream.write("\nTrial tool policy: official built-in Skills are " +
                         ("enabled" if policy.builtin else "disabled") +
                         "; user and external Skills are disabled. Direct web tools are " +
                         ("enabled" if self.config.agent.tools.web else "disabled") +
                         "; multi-Agent delegation is " +
                         ("enabled" if self.config.agent.tools.multi_agent else "disabled") + ".\n")
        private_root = self.config.private_root
        private_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.config.temporary_private:
            self._check_temporary_root()
        private_dir = private_root / self.root.name / task_id
        if private_dir.exists():
            raise RuntimeError(f"private task state already exists without a recorded attempt: {private_dir}")
        private_dir.mkdir(parents=True, mode=0o700)
        try:
            runtime = self.adapter.prepare(directory, private_dir, int(task["time_limit_minutes"]) * 60)
        except Exception:
            if self.config.temporary_private:
                shutil.rmtree(private_dir)
            raise
        atomic_json(runtime_path, {"shell": runtime.shell,
                                  "mounts": [{"source": str(mount.source),
                                              "target": mount.target,
                                              "readonly": mount.readonly}
                                             for mount in runtime.mounts],
                                  "environment": list(runtime.environment),
                                  "audit_home": str(runtime.audit_home) if runtime.audit_home else None})
        return directory, runtime

    def _container_state(self, name: str) -> dict[str, Any] | None:
        result = subprocess.run(["docker", "inspect", "--format", "{{json .State}}", name],
                                capture_output=True, text=True)
        return json.loads(result.stdout) if result.returncode == 0 else None

    def _finalize_agent(self, task: dict[str, Any], directory: Path,
                        runtime: AdapterRuntime, state: dict[str, Any], elapsed: float,
                        *, recovered: bool = False) -> Path:
        task_id = task["id"]
        private_dir = self.config.private_root / self.root.name / task_id
        if self.config.temporary_private and self.config.private_root.exists():
            self._check_temporary_root()
        audit = self.adapter.audit(directory, runtime)
        if not audit.initialized or not audit.binding_verified:
            raise RuntimeError(f"{task_id} did not prove the requested model/effort binding")
        seconds = int(task["time_limit_minutes"]) * 60
        exit_code = int(state.get("ExitCode", -1))
        # GNU timeout can itself receive SIGKILL when escalating to the whole
        # process group. Only accept 137 at the configured escalation time.
        forced_deadline = (
            exit_code == 137
            and abs(elapsed - seconds - TASK_TIMEOUT_GRACE_SECONDS) <= 2
            and (f"exec timeout --signal=INT --kill-after={TASK_TIMEOUT_GRACE_SECONDS}s "
                 f"{seconds}s ") in runtime.shell
        )
        deadline = (exit_code == 124 and elapsed >= seconds - 2) or forced_deadline
        # Docker's OOM flag is sticky even when only a child was killed and
        # the CLI subsequently recovered and delivered successfully. Preserve
        # that evidence without discarding an otherwise completed task.
        completed_after_child_oom = bool(state.get("OOMKilled") and exit_code == 0
                                         and audit.completed and not audit.failed)
        if state.get("OOMKilled") and not completed_after_child_oom:
            raise RuntimeError(f"{task_id} candidate container exceeded the benchmark RAM limit")
        if self.adapter.requires_completion_event is True and not deadline and not audit.completed:
            raise RuntimeError(f"{task_id} Agent log has no successful completion event")
        if audit.failed and not deadline:
            raise RuntimeError(f"{task_id} Agent/API failed before the task deadline")
        if exit_code not in (0, 124) and not deadline:
            raise RuntimeError(f"{task_id} candidate exited unexpectedly: {exit_code}")
        self.adapter.finalize(directory, private_dir, runtime)
        submission = directory / "submission"
        if not submission.exists():
            from evaluator.common.delivery_check import GENERATED_ROOT_ENTRIES

            workspace = directory / "workspace"
            generated = GENERATED_ROOT_ENTRIES - {"results.json"}
            ignore_cache = shutil.ignore_patterns("__pycache__", "*.pyc")

            def ignore(path: str, names: list[str]) -> set[str]:
                ignored = ignore_cache(path, names)
                if Path(path) == workspace:
                    ignored.update(generated.intersection(names))
                return ignored

            with tempfile.TemporaryDirectory(prefix=".submission-", dir=directory) as stage:
                snapshot = Path(stage) / submission.name
                shutil.copytree(workspace, snapshot, symlinks=True, ignore=ignore)
                snapshot.rename(submission)
        record = {
            "task_id": task_id, "model": self.config.agent.model,
            "reasoning_effort": self.config.agent.reasoning_effort,
            "exit_code": exit_code, "elapsed_seconds": min(elapsed, seconds),
            "tokens": audit.tokens, "session_id": audit.session_id,
            "stop_reason": "development_time_limit" if deadline else None,
            "recovered_completed_attempt": recovered, "finished_utc": utc(),
            "container_oom_observed": bool(state.get("OOMKilled")),
            "completed_after_child_oom": completed_after_child_oom,
        }
        atomic_json(directory / "container_exit.json", state)
        atomic_json(directory / "agent_result.json", record)
        self._discard_temporary_state(task_id)
        self.event("AGENT_RECOVERED" if recovered else "AGENT_FINISH", **record)
        self._summary()
        return directory

    def _check_disk(self, directory: Path, container: str | None = None) -> int:
        """Count only candidate-writable files, excluding host logs and read-only kits."""
        assert self.manifest is not None
        limit = disk_limit_bytes(self.manifest["hardware_limit"])
        used = sum(disk_usage(directory / name) for name in ("workspace", "agent_home", "tmp"))
        used += disk_usage(self.config.private_root / self.root.name / directory.name)
        if used > limit:
            if container is not None:
                subprocess.run(["docker", "stop", "--time", "10", container], capture_output=True)
            raise RuntimeError(f"{directory.name} exceeded the benchmark disk limit ({used} > {limit} bytes)")
        return used

    def _recover_agent(self, task: dict[str, Any], directory: Path,
                       runtime: AdapterRuntime) -> Path | None:
        if (directory / "agent_result.json").is_file():
            if not (directory / "submission").is_dir():
                raise RuntimeError(f"{task['id']} is marked complete without a submission")
            self._discard_temporary_state(task["id"])
            return directory
        run = directory / "run_manifest.json"
        clock_path = directory / "workspace/TRIAL_CLOCK.json"
        if not run.is_file() or not clock_path.is_file():
            return None
        metadata = json.loads(run.read_text())
        state = self._container_state(metadata["container"])
        if state is None:
            raise RuntimeError(f"{task['id']} started but its container evidence is missing")
        clock = json.loads(clock_path.read_text())
        deadline = float(clock["deadline_epoch"])
        next_sample = 0.0
        while state.get("Running"):
            if time.monotonic() >= next_sample:
                self._check_disk(directory, metadata["container"])
                next_sample = time.monotonic() + DISK_SAMPLE_SECONDS
            if time.time() > deadline + 30:
                subprocess.run(["docker", "stop", "--time", "10", metadata["container"]],
                               capture_output=True)
            time.sleep(2)
            state = self._container_state(metadata["container"])
            if state is None:
                raise RuntimeError("candidate container vanished during recovery")
        self._check_disk(directory)
        recovered_log = directory / "session.recovered.jsonl"
        with recovered_log.open("w") as stream:
            subprocess.run(["docker", "logs", metadata["container"]], stdout=stream,
                           stderr=subprocess.STDOUT, text=True, check=False)
        session = directory / "session.jsonl"
        if session.is_file():
            shutil.copy2(session, directory / "session.before_recovery.jsonl")
        shutil.copy2(recovered_log, session)
        finished = dt.datetime.fromisoformat(state["FinishedAt"].replace("Z", "+00:00")).timestamp()
        elapsed = max(0.0, finished - float(clock["started_epoch"]))
        return self._finalize_agent(task, directory, runtime, state, elapsed, recovered=True)

    def develop(self, task: dict[str, Any]) -> Path:
        task_id = task["id"]
        directory, runtime = self._prepare_task(task)
        recovered = self._recover_agent(task, directory, runtime)
        if recovered is not None:
            return recovered
        private_dir = self.config.private_root / self.root.name / task_id
        if self.config.temporary_private:
            self._check_temporary_root()
        self.adapter.before_start(directory, private_dir, runtime)
        container = f"ic-bcmk-{self.config.agent.adapter}-{self.root.name[-8:]}-{task_id.lower()}-{uuid.uuid4().hex[:6]}"
        hardware = self.manifest["hardware_limit"]  # type: ignore[index]
        command = docker_command(self.config, directory, runtime, container,
                                 cpus=hardware["vcpu"], memory_gib=hardware["ram_gib"])
        atomic_json(directory / "command.json", command)
        atomic_json(directory / "run_manifest.json", {
            "task_id": task_id, "model": self.config.agent.model,
            "reasoning_effort": self.config.agent.reasoning_effort,
            "adapter": self.config.agent.adapter, "container": container,
            "time_limit_seconds": int(task["time_limit_minutes"]) * 60,
            "token_usage_policy": "record_only", "token_stop_enabled": False,
            "resource_limits": hardware,
        })
        log_path = directory / "session.jsonl"
        process = None
        try:
            with log_path.open("w") as log:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
                for _ in range(450):
                    if process.poll() is not None:
                        raise RuntimeError(f"{task_id} container failed before the start gate")
                    state = self._container_state(container)
                    if state and state.get("Running"):
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError(f"{task_id} container did not become ready")
                started = time.time()
                seconds = int(task["time_limit_minutes"]) * 60
                atomic_json(directory / "workspace/TRIAL_CLOCK.json", {
                    "task_id": task_id, "model": self.config.agent.model,
                    "started_epoch": started, "deadline_epoch": started + seconds,
                    "started_utc": utc(), "time_limit_seconds": seconds,
                })
                (directory / "tmp/start_trial").touch()
                self.event("AGENT_START", task=task_id, model=self.config.agent.model,
                           reasoning_effort=self.config.agent.reasoning_effort,
                           limit_minutes=task["time_limit_minutes"], container=container)
                heartbeat = next_sample = 0.0
                peak_disk = 0
                while process.poll() is None:
                    now = time.monotonic()
                    audit = self.adapter.audit(directory, runtime)
                    if now >= next_sample:
                        current_disk = self._check_disk(directory, container)
                        peak_disk = max(peak_disk, current_disk)
                        next_sample = now + DISK_SAMPLE_SECONDS
                    atomic_json(directory / "telemetry.json", {
                        "utc": utc(), "elapsed_seconds": time.time() - started,
                        "tokens": audit.tokens, "disk_bytes": current_disk,
                        "peak_disk_bytes": peak_disk,
                    })
                    if now - heartbeat >= 60:
                        self.event("AGENT_HEARTBEAT", task=task_id,
                                   elapsed_seconds=round(time.time() - started), tokens=audit.tokens)
                        heartbeat = now
                    time.sleep(1)
                process.wait(timeout=30)
            state = self._container_state(container)
            if state is None:
                raise RuntimeError(f"{task_id} container evidence disappeared")
            # Polling logs and sampling disk usage can finish well after Docker.
            finished = dt.datetime.fromisoformat(state["FinishedAt"].replace("Z", "+00:00")).timestamp()
            elapsed = max(0.0, finished - started)
            self._check_disk(directory)
            return self._finalize_agent(task, directory, runtime, state, elapsed)
        finally:
            subprocess.run(["docker", "stop", "--time", "2", container], capture_output=True)
            if process is not None and process.poll() is None:
                process.wait(timeout=30)

    def _grader_command(self, task: dict[str, Any], directory: Path, output: Path) -> list[str]:
        if not self.config.grader.command:
            return [sys.executable, "-B", str(self.frozen / "evaluator/grade.py"),
                    "--config", str(self.config.path), "--task", task["id"], "--worker"]
        result = json.loads((directory / "agent_result.json").read_text())
        values = {
            "task_id": task["id"], "trial_root": str(self.root),
            "task_root": str(directory), "submission": str(directory / "submission"),
            "grading": str(output), "repo_root": str(self.config.repo_root),
            "frozen_repo": str(self.frozen), "elapsed_seconds": str(result["elapsed_seconds"]),
        }
        try:
            return [item.format(**values) for item in self.config.grader.command]
        except KeyError as error:
            raise ValueError(f"unknown grader command placeholder: {error}") from error

    def grade(self, task: dict[str, Any], directory: Path) -> dict[str, Any]:
        task_id = task["id"]
        output = self.root / "grading" / task_id
        report = reusable_grade_report(output / "report.json", self.config.grader.cpu_weight)
        cached = report is not None
        if report is None:
            report = self._run_grade_job(task, directory, output)
        if report.get("task_id") != task_id:
            raise RuntimeError(f"grader report task ID does not match {task_id}")
        pending = report["status"] == DELIVERY_ATTRIBUTION_PENDING
        if pending or not cached:
            self.event("GRADE_PENDING" if pending else "GRADE_FINISH", task=task_id,
                       status=report["status"], functional=report.get("functional_total"),
                       ppa=report.get("ppa_score"), display=None if pending else report.get("display_score"))
            self._summary()
        return report

    def _run_grade_job(self, task: dict[str, Any], directory: Path, output: Path) -> dict[str, Any]:
        task_id = task["id"]
        report_path = output / "report.json"
        output.mkdir(parents=True, exist_ok=True)
        command = self._grader_command(task, directory, output)
        self.event("GRADE_QUEUED", task=task_id)
        request = output / "grade_job.json"
        request_data = {
            "command": command, "cwd": str(self.frozen),
            "driver_log": str(output / "driver.log"),
            "lock": str(self.config.grader.lock), "report": str(report_path),
            "status": str(output / "job_status.json"),
            "pythonpath": str(self.frozen),
        }
        if self.config.grader.cpu_weight is not None:
            request_data["cpu_weight"] = self.config.grader.cpu_weight
        atomic_json(request, request_data)
        self.event("GRADE_START", task=task_id)
        with (output / "grade_job.log").open("a") as job_log:
            process = subprocess.Popen(
                [sys.executable, str(self.frozen / "benchmark/runner/grade_job.py"), str(request)],
                stdout=job_log, stderr=subprocess.STDOUT)
            heartbeat = 0.0
            while process.poll() is None:
                now = time.monotonic()
                if now - heartbeat >= 60:
                    self.event("GRADE_HEARTBEAT", task=task_id, phase=grade_job_phase(output) or "starting",
                               log=str(output / "driver.log"))
                    heartbeat = now
                time.sleep(1)
            returncode = process.wait()
        report = reusable_grade_report(report_path, self.config.grader.cpu_weight)
        phase = grade_job_phase(output)
        # Frozen older job wrappers returned 75 after a successful, attested
        # grader wrote a report that still needed a delivery decision.
        legacy_delivery_pending = (returncode == 75 and phase == "retryable_report"
                                   and report is not None
                                   and report["status"] == DELIVERY_ATTRIBUTION_PENDING)
        if report is None or (returncode and not legacy_delivery_pending):
            raise RuntimeError(f"grader failed for {task_id} with exit {returncode} ({phase or 'unknown phase'})")
        return report

    @cached_property
    def _suite_scorer(self) -> Callable[[dict], dict]:
        # The scorer resolves score_rules.json relative to its own file. A
        # resumed trial must use the same snapshot as its host grading jobs.
        path = self.frozen / "evaluator/common/scoring.py"
        if not path.is_file():
            path = self.frozen / "evaluator/score_run.py"  # Existing trial snapshots.
        spec = importlib.util.spec_from_file_location("frozen_score_run", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load frozen suite scorer from {path}")
        scorer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scorer)
        return partial(scorer.weighted_suite_score, rules=scorer.load_rules())

    def _summary(self) -> dict[str, Any]:
        with self._event_lock:
            score_suite = self._suite_scorer
            rows = []
            scores = {}
            developed = 0
            for task in self.tasks:
                task_id = task["id"]
                output = self.root / "grading" / task_id
                agent = self.root / "tasks" / task_id / "agent_result.json"
                developed += agent.is_file()
                report = reusable_grade_report(output / "report.json", self.config.grader.cpu_weight)
                if report is not None and report.get("task_id") == task_id:
                    if is_final_report(report):
                        score = report.get("display_score")
                        try:
                            score_suite({task_id: score})
                        except (ValueError, OverflowError):
                            score = None
                        if score is None:
                            report = {**report, "status": "invalid_score", "display_score": None}
                        else:
                            scores[task_id] = score
                    else:
                        report = {**report, "display_score": None}
                    rows.append(report)
                elif agent.is_file():
                    status = grade_job_phase(output) or "grading_queued"
                    rows.append({"task_id": task_id, "status": status,
                                 "functional_total": None, "ppa_score": None,
                                 "time_score": None, "display_score": None})
            aggregate = score_suite(scores)
            summary = {
                "model": self.config.agent.model,
                "reasoning_effort": self.config.agent.reasoning_effort,
                "developed_tasks": developed, "graded_tasks": len(scores),
                "tasks": rows, **aggregate,
            }
            atomic_json(self.root / "summary.json", summary)
            return summary

    def run(self) -> None:
        if (self.root / "AWAITING_USER_CONFIRMATION").exists():
            raise RuntimeError("trial is awaiting explicit user confirmation; no model session started")
        self.initialize(check_environment=True)
        self._summary()
        pipeline = DevelopmentGradingPipeline(
            self.tasks, self.develop, self.grade,
            stopped=lambda: (self.root / "STOP").exists(), event=self.event)
        try:
            pipeline.run()
        finally:
            summary = self._summary()
        if (self.root / "STOP").exists():
            self.event("SUITE_STOPPED")
        elif summary["graded_tasks"] < len(self.tasks):
            self.event("SUITE_GRADING_PENDING", model=self.config.agent.model,
                       developed_tasks=summary["developed_tasks"], graded_tasks=summary["graded_tasks"])
        else:
            self.event("SUITE_COMPLETE", model=self.config.agent.model,
                       developed_tasks=summary["developed_tasks"], graded_tasks=summary["graded_tasks"])

    def main(self, *, preflight_only: bool = False) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / "controller.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if preflight_only:
                self.initialize(check_environment=True)
                self.event("PREFLIGHT_PASS")
            else:
                self.run()
