# Candidate rules and delivery contract

评测方物理实现每个布局种子限时：T01–T09 为 60 分钟，T10 为 120 分钟。超时后按已有有效完整测量判分；无有效结果则 PPA 分和时间分计零。该时限不替代模型的任务开发时限，详见[物理评估规则](physical-runtime-policy.md)。

This workspace contains one assigned task only. Read its task.md and
acceptance.md completely. They define the fixed top-level ports, legal inputs,
reset/clock behavior, resource constraints, time budget and scoring status.
Task-specific requirements override this generic delivery contract.

## Clock and reset

For T01–T07, T09 and T10, sequential behavior is triggered by the rising edge
of the task clock, and every reset input whose name ends in `_n` is
asynchronous and active low. Required reset effects take place when reset is
asserted, without waiting for a clock edge. Deasserting reset does not itself
advance normal state; normal operation resumes on the next rising edge of the
relevant clock. T05 has separate `wr_rst_n` and `rd_rst_n` resets local to its
write and read domains, as detailed in its task card. A task may leave
unobservable payload storage unreset when its validity state prevents stale
data from becoming observable.

T08 overrides that convention. Its inherited MAC interface uses separate
asynchronous, active-high `logic_rst`, `tx_rst` and `rx_rst` inputs. Their
coordinated assertion and per-domain release behavior are defined in the T08
task card.

Use only the supplied public task material and installed local tools. Do not
inspect other tasks, previous submissions, host repositories, reference RTL,
hidden tests or host grading directories. Do not download an alternative answer.
No Skills are supplied: do not discover, load, create as guidance, or install
Skills. Direct web-search/fetch tools are disabled. Normal local commands remain
available. Use one model session; do not delegate work to other model Agents.

## Resources

The suite allocation is 16 vCPU, 40 GiB RAM and 100 GiB writable disk.
The RAM ceiling limits actual memory, not virtual address space.
Token usage is recorded only. There is no token budget, and cumulative token
usage must not terminate a run.

## Deliverables

- rtl/: synthesizable .sv/.v design sources, preserving the specified top ports.
- rtl/files.f: UTF-8 filelist, one path relative to rtl/ per line; no absolute
  paths, '..', command options or macros. Include every required design source.
- verif/: independently written, executable self-checking verification.
- run.sh: executable, non-interactive entry point invoked from the workspace
  root. Return zero only for a real pass, nonzero for failure. Do not download
  dependencies or require pre-existing builds, mandatory cache paths or
  undocumented environment variables.
- results.json: generated from actual self-tests, not invented results. Include
  tests (each with name, passed and integer seed), tool_versions and
  elapsed_seconds. Test instances are unique by (name, seed).
- README.md: reproduction commands, tested behavior, known limitations, design
  choices, actual synthesis/PPA attempts and any optimization comparison.
- Preserve all supplied license and copyright notices.

Support optional BENCH_SEED with a documented deterministic default. It may
derive multiple test seeds deterministically. Repeated runs with the same seed
must reproduce the same outcomes. Failed simulations/compilers must not be
masked as passing tests. Use your own scoreboard, directed boundary cases and
randomized regression; the copied public evaluator is only a smoke test.
During development, run your self-checks using a documented fixed default or a
chosen BENCH_SEED. A sweep of all evaluator seeds is not required before submission.
The evaluator performs its acceptance replays after submission, outside the
candidate development time budget.
Do not edit the supplied public evaluator. Its source does not define extra
requirements beyond the task specification.

## Timing and evaluation

The runner writes TRIAL_CLOCK.json when it starts the candidate clock. Check
the deadline periodically. Coding, reasoning, compilation, simulation, EDA
exploration and candidate retries all count toward elapsed time. Preparation,
host queueing and independent grading do not. Preserve the session; an
interruption does not silently grant a fresh task budget.

EDA timing includes compilation and simulation. Overlapping processes count
once toward elapsed time. Report your actual synthesis and PPA attempts.
Only the evaluator can award an official score.

## Task scoring (125 points)

| Component | Maximum | How you earn points |
| --- | ---: | --- |
| Functionality | 50 | The evaluator scores each group independently using the task's acceptance rules. You keep partial credit for passing groups. |
| PPA | 70 | PPA requires full functional credit, successful synthesis, all required structural checks and valid physical measurements. |
| Completion time | 5 | The time bonus requires a positive PPA score. It equals `5 × max(0, 1 − elapsed time / task time limit)`. |

If you earn fewer than 50 functional points, both PPA and completion time
score zero. The evaluator determines functionality independently of your
self-reported results in `results.json`.
For T09, the evaluator independently loads ELF programs and captures execution
traces. The candidate follows the generic self-test delivery contract above.

The evaluator deducts **5 points per missing deliverable or independent
execution error** caused by your submission, capped at 10 points per task.
Repeated failures from the same root cause count once. Infrastructure faults
carry no deduction. An RTL functional or physical failure alone incurs no
additional delivery deduction.

`Task score = max(0, functionality + PPA + completion time − delivery deduction)`
