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

The default `task_language: en` selects `task.md`. Set `task_language: original` to use the Chinese `task.zh-CN.md`. Each workspace receives a single `task.md` including acceptance and scoring.

Copy `benchmark/runner/runner.example.yaml` outside the repository and replace local paths. The file contains policy and paths, never credentials. Set `orfs_root` and a machine-wide `grader.lock`. By default, the frozen [evaluator/grade.py](../../evaluator/grade.py) handles T01–T10 and replays the candidate's `run.sh` in a separate offline container. T10 gate-level power compilation uses Verilator on the host PATH unless `grader.t10_compiler_root` points to an installation containing `bin/verilator`.

See [independent grading](../../evaluator/README.en.md#independent-grading) to evaluate any answer with the current checkout. To grade with the original trial configuration and frozen rules, use the command below. It uses the same lock, reuses valid reports and never starts a model.

```bash
python3 evaluator/grade.py --config /path/to/local-runner.yaml --task T08
```

An optional host-only `grader.command` argument list overrides the built-in grader. It must include `{task_id}` and write `{grading}/report.json`. Supported placeholders are `{task_id}`, `{trial_root}`, `{task_root}`, `{submission}`, `{grading}`, `{repo_root}`, `{frozen_repo}`, and `{elapsed_seconds}`.

`agent.tools.web: false` disables built-in web search and fetch tools. It allows the CLI to contact the model service and does not by itself restrict shell networking.

For mcode, install Node.js and select the package's `cli.js` with its bundled `configs/data-minimal.yaml`. Set `agent.options.provider` to the provider ID. Keep the profile outside the repository, trial and tool mounts. Use a `custom_provider` entry for `anthropic-messages` or `openai-completions` with `options.baseURL` and `options.apiKey`, or an `env` mapping with `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`. Optional `agent.options.base_url` checks the endpoint. Each task has a private data directory. The CLI receives `--effort` and reports usage including cache reads and writes.

A final report must include the matching `task_id`, a `status` of `scored` or `scored_candidate_failure`, and a numeric `display_score`. Use `delivery_attribution_pending` for unresolved delivery checks.

Preflight and run:

```bash
python3 -m benchmark.runner /path/to/local-runner.yaml --preflight-only
tmux new-session -s ic-bcmk-run \
  "cd /path/to/ic_bcmk && python3 -m benchmark.runner /path/to/local-runner.yaml"
```

Creating `STOP` in the trial root prevents the next task from starting without deleting the active or completed evidence. See the Chinese README for the adapter matrix and regression-test command.
