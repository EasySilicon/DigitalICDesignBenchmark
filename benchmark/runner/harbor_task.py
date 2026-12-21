"""Prepare and run a single DICD task with Harbor's Docker trial runtime."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import re
import shutil
import tomllib

import yaml

from benchmark.runner.config import readonly_mounts
from benchmark.runner.container import _safe_target
from benchmark.runner.prepare_trial import ROOT, prepare


def stage(task: str, output: Path, *, language="en", orfs=None) -> Path:
    """Build one Harbor package. Only the public V1 workspace goes into environment/."""
    output = output.resolve()
    if output.is_relative_to(ROOT) or output in ROOT.parents:
        raise ValueError("choose an output directory outside the checkout")
    source = ROOT / "benchmark/tasks" / task
    if source.name != task or not (source / "task.toml").is_file():
        raise ValueError("unknown task")
    output.mkdir(parents=True, exist_ok=False)
    workspace = output / "workspace"
    meta = prepare(task, workspace, language=language,
                   orfs_root=orfs if task in ("T08", "T09", "T10") else None)
    package = output / task
    package.mkdir()
    shutil.copy2(source / "task.toml", package)
    spec = tomllib.loads((package / "task.toml").read_text())
    if spec["metadata"]["task_id"] != task or spec["agent"]["timeout_sec"] != meta["time_limit_minutes"] * 60:
        raise ValueError("Harbor metadata differs from V1")
    for name in ("tests", "solution"):
        shutil.copytree(source / name, package / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    prompt = workspace / "PROMPT.md"
    text = prompt.read_text().replace(
        "The clock starts only when the runner releases the start gate. Read\n"
        "TRIAL_CLOCK.json for the deadline and check remaining time periodically.",
        "Harbor enforces the wall-clock limit for the agent phase.")
    prompt.write_text(text)
    instruction = (workspace / "benchmark/tasks" / task / "task.md").read_text()
    # Harbor resolves instruction links relative to the package root.
    instruction = re.sub(r"\]\((?!#|[a-z]+:|/)", f"](environment/benchmark/tasks/{task}/", instruction)
    (package / "instruction.md").write_text(text + "\n" + instruction)
    workspace.rename(package / "environment")
    return package


def tool_mounts(data, config, output):
    mounts = []
    for mount in readonly_mounts(data, config.parent):
        _safe_target(mount.target)
        path = mount.source.resolve(strict=True)
        if any(root.is_relative_to(path) or path.is_relative_to(root)
               for root in (ROOT, output, config)) or path.name == "docker.sock":
            raise ValueError("unsafe tool mount")
        mounts.append(dict(type="bind", source=str(path), target=mount.target, read_only=True))
    kit = output / "public_eda"
    if kit.exists():
        target = "/opt/benchmark_eda" if (kit / "task.json").is_file() else "/opt/t08_eda"
        mounts.append(dict(type="bind", source=str(kit), target=target, read_only=True))
    return mounts


async def run(args):
    from harbor.models.trial.config import TrialConfig
    from harbor.trial.hooks import TrialEvent
    from harbor.trial.trial import Trial

    config = args.environment.resolve(strict=True)
    data = yaml.safe_load(config.read_text())
    output = args.output.resolve()
    orfs = (config.parent / Path(data["orfs_root"]).expanduser()).resolve()
    if not (orfs / "flow/Makefile").is_file():
        raise ValueError("missing ORFS installation")
    package = stage(args.task, output, language=args.language, orfs=orfs)
    runtime = dict(type="docker", mounts=tool_mounts(data, config, output),
                   env={"PATH": data["tool_path"], "OBJCACHE": ""})
    agent_key = "import_path" if ":" in args.agent else "name"
    trial_config = TrialConfig(
        task={"path": package}, trials_dir=output / "trials",
        agent={agent_key: args.agent, "model_name": args.model},
        environment=runtime,
        verifier={"import_path": "evaluator.harbor_verifier:V1Verifier",
                  "kwargs": {"settings": str(config), "language": args.language}},
    )
    trial = await Trial.create(trial_config)

    async def record_duration(event):
        timing = event.result.agent_execution
        elapsed = (timing.finished_at - timing.started_at).total_seconds()
        trial.config.verifier.kwargs["elapsed"] = min(elapsed, trial.task.config.agent.timeout_sec)

    trial.add_hook(TrialEvent.AGENT_END, record_duration)
    result = await trial.run()
    if result.exception_info or not result.verifier_result:
        raise RuntimeError(f"Harbor trial failed, see {trial.paths.trial_dir}: {result.exception_info}")
    print(json.dumps(dict(trial=str(trial.paths.trial_dir), rewards=result.verifier_result.rewards)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=[f"T{i:02}" for i in range(1, 11)])
    parser.add_argument("--output", type=Path, required=True, help="new directory outside the repository")
    parser.add_argument("--environment", type=Path, required=True, help="V1 tool settings YAML")
    parser.add_argument("--language", choices=["en", "original"], default="en")
    parser.add_argument("--agent", default="oracle", help="Harbor agent name or module:Class")
    parser.add_argument("--model", help="Harbor model name for the agent")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
