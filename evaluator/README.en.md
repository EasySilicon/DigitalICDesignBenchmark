# Acceptance and grading

[中文](README.md)

Run the commands below from the repository root. All ten tasks use [grade.py](grade.py). The submission directory must contain `rtl/files.f` and the RTL it lists. Independent grading requires the submission and the relevant [tools](../env/README.en.md). No model account is needed.

| Goal | Entry point | Inputs |
| --- | --- | --- |
| Check the interface and basic behavior | [public_check.py](public_check.py) | Public testbench, also available in the candidate workspace |
| Score functionality only | `grade.py --submission … --functional-only` | Current judges, skipping delivery replay, PPA and time points |
| Grade a submission or regrade an earlier answer | `grade.py --submission …` | Judges, scoring rules and baselines from the current checkout |
| Grade under the original trial configuration | `grade.py --config …` | Original runner configuration, trial directory and frozen snapshot |

## Independent grading

With Verilator and the [Python dependencies](../env/requirements-spec.txt) installed, use the T01 reference to check your setup. The public smoke test reports pass or fail. The independent judge awards points by acceptance group.

```bash
python3 evaluator/public_check.py T01 evaluator/reference/T01
out=$(mktemp -d)
python3 evaluator/grade.py --task T01 --submission evaluator/reference/T01 \
  --functional-only --output "$out"
cat "$out/report.json"
```

To grade your own RTL, set `--submission` to the answer directory, such as `tasks/T01/submission` from a previous trial. Use a new or empty output directory outside both the repository and the submission. Omit timing and physical options for functional-only runs.

Full grading replays the delivery in an offline container, then independently checks functionality. Physical measurement starts only after full functional credit and any task-specific eligibility checks. With Docker, host EDA tools and OpenROAD-flow-scripts (ORFS) installed, specify the tool directory and a machine-wide grading lock.

```bash
python3 evaluator/grade.py --task T01 --submission /data/answer \
  --orfs-root /opt/OpenROAD-flow-scripts --lock /scratch/physical-grade.lock \
  --elapsed-seconds 900 --output /scratch/t01-full
```

Alternatively, use `--environment /data/tools.yaml` with the fields shown in the [example configuration](../benchmark/runner/runner.example.yaml). These include `orfs_root`, `image`, `tool_path`, `readonly_mounts`, `grader.lock` and the optional `grader.t10_compiler_root`. Supply `--elapsed-seconds` only when development time was recorded. Otherwise the report gives the subtotal after deductions in `score_without_time` and leaves time points and the leaderboard score unset.

## Grading under the original trial configuration

Keep the original trial directory and configuration. Use the [runner](../benchmark/runner/README.en.md) to grade a submitted task, for example T08.

```bash
python3 evaluator/grade.py --config /data/trial/runner.yaml --task T08
```

The runner checks the configuration and submission state, then invokes the built-in grader from the snapshot or the configured external command. Results go to `grading/T08/` in the trial directory. To evaluate the same RTL with updated judges, use independent grading with a fresh output directory.

## Reading results

| File | What to check |
| --- | --- |
| `report.json` | Start with `status`, `functional_total` and component scores. A status of `delivery_attribution_pending` requires review of a delivery issue |
| `functional.json` | Passed and total cases by acceptance group, with failure details |
| `functional_score.json` | Functional credit and eligibility before physical measurement |
| `delivery.json`, `score_input.json` | Delivery replay and scoring inputs for full grading |
| `evaluation.json` | Evaluator snapshot digest, grading mode and timing source for independent runs |

[Scoring rules](common/score_rules.json) define component and task weights. The [scoring policy](../benchmark/scoring-policy.md) covers delivery deductions, timeouts and eligible seeds. Each [reference directory](reference/) contains RTL and a `qualification.json` record. The [PPA baselines](../benchmark/ppa-baselines.json) supply the official measurements.

## Measurement by task

The [task registry](tasks/registry.py) binds each task to its functional judge and measurement routine. The [shared grading flow](common/grading.py) handles delivery replay, RTL identity checks and scoring. Each task has an independent functional entry point at `evaluator/tasks/Txx/check.py`.

| Task | Measurement scope and specialized checks |
| --- | --- |
| T01–T07 | [Whole-design routing](physical/route.py) and [gate-level power](physical/power.py). T01 uses [fixed vectors](tasks/T01/power_vectors.py). T05 also checks [CDC structure](tasks/T05/cdc.py) |
| T08 | After [SRAM mapping](physical/T08/), replay 111 functional runs and 270 concurrency stress runs before measuring the full MAC including macros |
| T09 | [CPU checks](tasks/T09/) cover instructions, the bus, resets and cycle behavior. [cpu_workload](physical/grading.py) verifies the fixed ELF. The shared flow routes the entire CPU and measures gate activity for energy per retired instruction |
| T10 | [Array evaluation](tasks/T10/README.md) checks strict arithmetic, sustained throughput and connectivity across 256 PEs. Area and energy cover the full design. Timing uses paths inside the routed PE |

## Extending and testing the evaluator

1. Keep task-specific judges, independent oracles and fault injection under [tasks/](tasks/). Match group IDs to the [scoring rules](common/score_rules.json). Verify each new check against a correct reference and compilable faulty variants.
2. Select the measurement routine in [registry.py](tasks/registry.py). Reuse [routed](physical/grading.py) for whole-design measurement and supply a preparation function for custom stimuli or mapping. Check which files the [workspace builder](../benchmark/runner/prepare_trial.py) exposes.
3. Add regressions under [tests/](tests/). Check the [task contracts](../benchmark/tasks/) and reference qualification after changes to task text, scores or measurement dependencies.

```bash
python3 benchmark/tasks/validate_spec.py
python3 -m unittest discover -s evaluator
```

For reference validation, see [T08 SRAM qualification](physical/T08/qualify.py), [T09 reference qualification](tasks/T09/freeze.py) and [T10 mutation testing](tasks/T10/README.md#变异测试).
