<p align="center">
  <a href="https://dicd.easysilicon.top">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="benchmark/assets/dicd-logo-dark.svg" />
      <source media="(prefers-color-scheme: light)" srcset="benchmark/assets/dicd-logo-light.svg" />
      <img src="benchmark/assets/dicd-logo-light.svg" height="80" alt="DICD — Digital IC Design Benchmark" />
    </picture>
  </a>
</p>

<p align="center"><strong>[&nbsp;<a href="https://dicd.easysilicon.top">Live Leaderboard · dicd.easysilicon.top</a>&nbsp;]</strong></p>

<p align="center">
  <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="https://dicd.easysilicon.top">
    <img alt="Leaderboard" src="https://img.shields.io/badge/Leaderboard-dicd.easysilicon.top-2563eb" />
  </a>
  <a href="#tasks">
    <img alt="Tasks" src="https://img.shields.io/badge/Tasks-T01--T10%20RTL--to--PPA-0f766e" />
  </a>
  <a href="env/README.en.md">
    <img alt="EDA" src="https://img.shields.io/badge/EDA-Open--Source%20%2B%20ASAP7-7c3aed" />
  </a>
  <a href="LICENSE">
    <img alt="License" src="https://img.shields.io/badge/License-Apache--2.0-blue" />
  </a>
</p>

---

**Digital IC Design Benchmark for Agents** evaluates whether frontier models, working through coding agents under a fixed specification, tool environment, compute budget, and deadline, can handle end-to-end digital IC engineering: specification comprehension, RTL design, independent verification, debugging, PPA optimization, and reproducible delivery.

- **End-to-end delivery:** covers both greenfield designs and brownfield RTL repair/extension, requiring synthesizable RTL, candidate self-tests, and a reproducible entry point.
- **Independent acceptance and tiered ranking:** evaluator-owned testbenches and behavioral models grade fixed DUT ports; candidate self-reported PASS messages are not trusted. Priority is **functionality → PPA → completion time**.
- **Open-source and self-contained:** built on Verilator, Yosys, OpenROAD, ORFS, and the vendored [ASAP7](vendor/asap7/) platform—**no commercial EDA license required**.
- **Controlled harness experiments:** supports comparing Skills, multi-agent orchestration, and quality gates under identical tasks and budgets (token usage is recorded without a cap).

## Historical pilot results

[![Model weighted score leaderboard](results/model-score-leaderboard.svg)](https://dicd.easysilicon.top)

The chart shows 21 of the 22 models tested, sorted by weighted display score. [GPT-6.3-Astra](results/gpt-6.3-astra/summary.json) earned the highest score at **93.15/125**.

[All results and development times](results/README.md) · [Per-task comparisons and failure analysis](results/model-score-comparison.md) · [Token usage](results/token-usage.md)

## Tasks

The current suite is `ic-delivery-rtl-v0.3` (pre-release `design_only`), containing **ten tasks (T01–T10)** with bilingual specifications, independent evaluators, and three-seed 1 GHz ASAP7 reference baselines.

| ID | Task | IC design domain | Capabilities exercised | Time limit | Weight |
| --- | --- | --- | --- | ---: | ---: |
| T01 | [SerDes RX comma aligner](benchmark/tasks/T01/instruction.md) | Serial-link PCS & symbol sync | Cross-slice bit windows, alignment training, word assembly, lock/relock | 30 min | 3% |
| T02 | [Parameterized synchronous FIFO](benchmark/tasks/T02/instruction.md) | Stream buffering & storage | ready/valid, simultaneous push/pop, empty/full, non-power-of-two wrap | 60 min | 3% |
| T03 | [APB4 timer peripheral](benchmark/tasks/T03/instruction.md) | Register peripherals & FSMs | APB timing, byte writes, W1C, interrupts, event priorities | 90 min | 6% |
| T04 | [ready/valid round-robin arbiter](benchmark/tasks/T04/instruction.md) | Multiport flow control | Fairness, sustained contention, payload retention under backpressure | 90 min | 6% |
| T05 | [Asynchronous FIFO](benchmark/tasks/T05/instruction.md) | CDC & dual-clock buffering | Gray pointers, two-stage synchronizers, conservative flags, dual-domain reset | 120 min | 6% |
| T06 | [AXI4-Lite to APB4 bridge](benchmark/tasks/T06/instruction.md) | On-chip interconnect | Independent AW/W arrival, concurrent R/W, wait states, stalls, errors | 120 min | 10% |
| T07 | [Direct-mapped write-back cache](benchmark/tasks/T07/instruction.md) | Memory hierarchy | Tag/index, dirty replacement, write allocate, byte enables, dual-side stalls | 120 min | 10% |
| T08 | [1GbE MAC bug fix & VLAN admission](benchmark/tasks/T08/instruction.md) | Brownfield Ethernet MAC | Long-spec & large-codebase comprehension, corner-case fixes, VLAN admission | 120 min | 11% |
| T09 | [RV32I five-stage pipelined CPU](benchmark/tasks/T09/instruction.md) | Processor microarchitecture | Five-stage pipeline, forwarding/hazards, variable-latency memory, precise traps & CSRs | 120 min | 20% |
| T10 | [Multi-precision systolic matrix multiply](benchmark/tasks/T10/instruction.md) | NPU / spatial array | 256-PE systolic mesh, multi-format exact arithmetic, sustained-stream throughput | 240 min | 25% |

## Scoring and acceptance overview

| Component | Max | Core rules |
| --- | ---: | --- |
| Functionality | 50 | Independent port acceptance and automatic netlist checks (e.g., T05 CDC, T10 256-PE mesh); partial scores are kept |
| PPA | 70 | Requires full functional credit and applicable structural and synthesis checks. Area, delay and energy are scored relative to a 35-point reference, with penalties for timing and DRC violations |
| Completion time | 5 | Requires full functional credit and PPA > 0. Awards 5 points multiplied by the fraction of the time budget remaining, down to zero |

**Display score** is `max(0, functionality + PPA + time − delivery deductions)` per task. Deductions are capped at 10 points per task. The suite display score is the weighted sum using the table above, out of 125.

**Suite ranking** compares the number of tasks with full functional credit, then total functionality points. For ties, only tasks with full functional credit count. The higher sum of PPA bucket indices wins, followed by the lower sum of time fractions used across those tasks.

T10 uses strict V1 numerical precision. The v16 baseline covers whole-design area and energy, measures timing inside each PE and estimates peripheral power with zero wire length.

[Scoring and ranking](benchmark/README.en.md#evaluation-and-ranking) · [PPA methodology](benchmark/README.en.md#ppa) · [Delivery deductions and evaluation limits](benchmark/scoring-policy.md)

## Quick start

Run these commands from the repository root with Python 3.12 and `venv` support (`python3-venv` on Ubuntu).

### 1. Environment setup and spec validation

```bash
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r env/requirements-spec.txt
python3 env/check_env.py --profile spec
python3 benchmark/tasks/validate_spec.py
```

### 2. Verify grading with a reference design

This example requires [Verilator and a C++ toolchain](env/README.en.md). The public smoke test should pass and independent functional grading should return **50/50**.

```bash
python3 evaluator/public_check.py T01 evaluator/reference/T01
out=$(mktemp -d)
python3 evaluator/grade.py --task T01 --submission evaluator/reference/T01 \
  --functional-only --output "$out"
```

All ten tasks use `grade.py`. To grade your own RTL, set `--task` to the task ID and `--submission` to the directory containing `rtl/files.f`. See `$out/report.json` for details. The [full grading guide](evaluator/README.en.md#independent-grading) covers delivery checks, PPA measurement and development time.

### 3. Run agent evaluations

From the repository root, create a workspace next to the checkout for configurations, submissions and grading reports.

```bash
python3 -m benchmark.runner init ../dicd-work
```

Review the local CLI, login profile path, model, reasoning effort and `orfs_root` in `../dicd-work/config/runner.yaml`. The default example uses Kimi. For another CLI, add `--adapter` with `codex`, `claude`, `zcode`, `mcode` or `antigravity` to the initialization command. Each task starts a fresh session. Add `--keep-private` to retain private CLI files. See the [runner guide](benchmark/runner/README.en.md) for details.

Run the preflight check first. The second command starts the evaluation.

```bash
python3 -m benchmark.runner ../dicd-work/config/runner.yaml --preflight-only
python3 -m benchmark.runner ../dicd-work/config/runner.yaml
```

To preview a single task’s materials separately, generate a workspace. Tasks default to English. Add `--language original` for Chinese.

```bash
workspace=$(mktemp -d)
python3 benchmark/runner/prepare_trial.py T03 "$workspace"
```

### 4. Run a Harbor training trial

With Docker Compose v2 and the [V1 grading tools](env/README.en.md) installed, use Python 3.12 and the tool settings from step 3. The oracle needs no model credentials. Use a new output path for every trial.

```bash
python3 -m pip install 'harbor==0.30.0'
python3 -m benchmark.runner.harbor_task T01 --agent oracle \
  --environment ../dicd-work/config/runner.yaml --output ../dicd-work/harbor/T01-oracle
```

Each [task](benchmark/tasks/) has a single instruction per language, public environment, example solution and verifier entry. This command stages the public workspace and starts a real Harbor trial with the [V1 verifier](evaluator/harbor_verifier.py). Running plain `harbor run -p` on a source directory omits the shared tools and host verifier. Use `--agent nop` for an empty submission or `--agent module:Class --model MODEL` for your Harbor agent. See the [training interface](benchmark/runner/README.en.md#harbor).

## Repository guide

| Location | Purpose |
| --- | --- |
| [benchmark/README.en.md](benchmark/README.en.md) | Shared task rules, delivery contract, acceptance, and PPA scoring |
| [benchmark/tasks/](benchmark/tasks/) | Task specifications, acceptance criteria and public testbenches |
| [benchmark/manifest.yaml](benchmark/manifest.yaml) | Task inventory, time limits and resource budgets |
| [evaluator/common/score_rules.json](evaluator/common/score_rules.json) | Task weights and acceptance group points |
| [benchmark/runner/](benchmark/runner/README.en.md) | Formal isolated experiment runner and CLI adapters |
| [evaluator/](evaluator/README.en.md) | Smoke tests, independent functional/structural/delivery checks, and PPA scorers |
| [results/](results/README.md) | Published model summaries, per-task comparisons, and token usage |
| [env/](env/README.en.md) | Open-source toolchain installation, self-checks, and compatibility patches |
| [vendor/](vendor/README.en.md) | ASAP7 platform, provenance, licenses, and file hashes |

## License and provenance

Repository-owned code and documentation use [Apache-2.0](LICENSE). Third-party materials (ACT4, ASAP7, starter RTL) retain their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [sources.lock.yaml](benchmark/sources.lock.yaml). This benchmark evaluates digital RTL delivery and relative PPA on a public predictive process and does not claim fabrication signoff or formal RISC-V/Ethernet certification.
