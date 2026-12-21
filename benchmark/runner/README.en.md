# Official experiment runner

`benchmark.runner` runs a full suite with two independent pipelines. Candidate tasks remain sequential, while completed submissions enter a separate serial host-grading queue. Waiting for the machine-wide physical-flow lock therefore never delays the next candidate task.

The runner enforces these boundaries:

- Time, CPU, RAM, disk, and token policy come only from `benchmark/manifest.yaml`; local configuration cannot add token, turn, monetary, or model-response limits.
- Every task receives a fresh workspace, Agent home, container, and session. The candidate sees only that task, the public EDA kit, and explicitly configured tool mounts.
- The repository, judges, reference RTL, other submissions, and prior sessions never enter the candidate container.
- A completed workspace is frozen as `submission/`. A task with `agent_result.json` is never sent to the model again.
- Host grading is single-file behind a global lock but runs independently from candidate development.
- `grading/Txx/job_status.json` distinguishes lock wait, active grading, failure, and completion; long jobs emit a grading heartbeat every minute.
- A grading error is recorded for that task and reported after the queue drains. A task awaiting delivery attribution retains its measurements and contributes no final score until resolved.
- Changed configuration, frozen inputs, model, or reasoning binding fail closed rather than silently altering an existing trial.
- Authentication values are never copied into the trial. Kimi mounts one shared mutable OAuth directory so concurrent processes do not create divergent refresh-token copies.

Adapters are included for Kimi CLI, Codex CLI, Claude Code, ZCode CLI, Antigravity and mcode. CLI-specific profile preparation, launch arguments, event parsing, model/effort checks, and credential handling live in `adapters.py`; orchestration, containers, clocks, recovery, archival, and grading queues are model-independent.

The default `task_language: en` selects `instruction.md`. Set `task_language: original` to use the Chinese `instruction.zh-CN.md`. Each workspace receives a single `task.md` including acceptance and scoring.

## Local configuration

Run from the repository root. The first command creates the default Kimi example. The second shows how to add a separate Codex trial in the same workspace.

```bash
python3 -m benchmark.runner init ../dicd-work
python3 -m benchmark.runner init ../dicd-work --adapter codex --name codex-01 --keep-private
```

`init` writes a configuration without starting the CLI or reading login files. The default name is `runner`. To resume a trial, use its existing configuration. Choose a different `--name` for a new trial.

- `config/<name>.yaml` holds paths and policies. Check `agent.binary`, `profile`, `model`, `reasoning_effort` and tool mounts. Fill in the model ID for all adapters except the Kimi example. Keep credentials out of the YAML.
- `trials/<name>/` stores the snapshot, submissions and grading reports. The first successful preflight binds the configuration to its snapshot. A failed initial preflight allows corrections and a retry.
- `locks/physical-grade.lock` serializes grading across trials in this workspace. If several workspaces share a host, point their `grader.lock` settings to the same file.
- `private/<name>/` retains per-task CLI files for auditing native session records when you select `--keep-private`. You can also set `private_root` manually. Keep this directory private as it may contain credentials.

The runner reuses the local CLI and specified login profile. Each task gets its own home and session. With `private_root` omitted, the runner stages private files under the host's `/tmp`, removes each task's files after submission and clears remaining state after the last submission. An interruption leaves files for recovery. Clearing temporary storage may prevent recovery.

Set `--orfs-root` or `ORFS_ROOT` to your OpenROAD-flow-scripts checkout. Discovery also checks the parent of `FLOW_HOME`, a sibling checkout and `/opt`. Fill in `orfs_root` if discovery fails. Set `OSS_CAD_SUITE` to mount that tool suite read-only.

Choose `--adapter kimi`, `codex`, `claude`, `zcode`, `mcode` or `antigravity`. Codex uses the profile directory, Claude uses a settings file and Antigravity uses a separate OAuth file. ZCode needs `zcode.cjs` and `agent.options.provider_config`. Verify any paths inferred from `PATH` before preflight.

## Grading

By default, the frozen [evaluator/grade.py](../../evaluator/grade.py) handles T01–T10 and replays the candidate's `run.sh` in a separate offline container. T10 gate-level power compilation uses Verilator on the host PATH unless `grader.t10_compiler_root` points to an installation containing `bin/verilator`.

See [independent grading](../../evaluator/README.en.md#independent-grading) to evaluate any answer with the current checkout. To grade with the original trial configuration and frozen rules, use the command below. It uses the same lock, reuses valid reports and never starts a model.

```bash
python3 evaluator/grade.py --config ../dicd-work/config/runner.yaml --task T08
```

An optional host-only `grader.command` argument list overrides the built-in grader. It must include `{task_id}` and write `{grading}/report.json`. Supported placeholders are `{task_id}`, `{trial_root}`, `{task_root}`, `{submission}`, `{grading}`, `{repo_root}`, `{frozen_repo}`, and `{elapsed_seconds}`.

`agent.tools.web: false` disables built-in web search and fetch tools. It allows the CLI to contact the model service and does not by itself restrict shell networking.

For mcode, install Node.js and select the package's `cli.js` with its bundled `configs/data-minimal.yaml`. Set `agent.options.provider` to the provider ID. Keep the profile outside the repository, trial and tool mounts. Use a `custom_provider` entry for `anthropic-messages` or `openai-completions` with `options.baseURL` and `options.apiKey`, or an `env` mapping with `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`. Optional `agent.options.base_url` checks the endpoint. Each task has a private data directory. The CLI receives `--effort` and reports usage including cache reads and writes.

A final report must include the matching `task_id`, a `status` of `scored` or `scored_candidate_failure`, and a numeric `display_score`. Use `delivery_attribution_pending` for unresolved delivery checks.

Preflight and run:

```bash
python3 -m benchmark.runner ../dicd-work/config/runner.yaml --preflight-only
tmux new-session -s ic-bcmk-run \
  "python3 -m benchmark.runner ../dicd-work/config/runner.yaml"
```

Creating `STOP` in the trial root prevents the next task from starting without deleting the active or completed evidence. See the Chinese README for the adapter matrix and regression-test command.

## Harbor

Use the [Harbor quick start](../../README.md#4-run-a-harbor-training-trial) with a trusted checkout and a fresh output directory. The launcher uses Harbor 0.30.0's Python API and Docker backend. The first run may pull images on the host. Agent and verifier containers use disabled networking. The environment YAML supplies `tool_path`, `readonly_mounts`, `orfs_root` and grading settings. Only mount the public toolchain. The launcher ignores the YAML's agent credentials and CLI selection.

- **Input.** Choose T01–T10 and optionally `--language original` for Chinese. The launcher builds a runnable package at `<output>/Txx` from that task and the shared V1 public assets. Only `environment/` goes into `/workspace`. Harbor supplies the selected instruction. The oracle alone receives `solution/` and runs the submitted self-check.
- **Agent.** Specify a built-in Harbor agent or an importable `module:Class` with `--agent`. Use `--model` for the model identifier. A custom agent can run inference on the host and interact with the offline sandbox through Harbor's environment API. Do not give a trainee access to the source checkout or the package root.
- **Return.** Harbor collects the V1 deliverables and stops the agent container. The host verifier restores trusted public files, invokes `tests/test.sh` and replays the handoff in an isolated container. It uses the V1 grading pipeline, including ASAP7 and the T10 v16 policy. No agent container needs the Docker socket. The verifier timeout is 12 hours. Only Harbor's agent execution interval counts toward completion time.
- **Reward.** Read `verifier_result.rewards.reward` from `<output>/trials/<trial>/result.json`. The value is the final V1 display score divided by 125. The original 50 + 70 + 5 breakdown and delivery deductions appear in `grading/report.json` under that trial. An empty T01 submission earns zero. Tool errors, incomplete collection and pending attribution have no final reward. Keep them out of training samples.
