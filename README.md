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

## Evaluated models and results

[![Model weighted score leaderboard](results/model-score-leaderboard.svg)](https://dicd.easysilicon.top)

The chart shows weighted T01–T10 scores for 21 of the 22 evaluated models (out of 125, including delivery deductions; T10 uses strict V1 numerical precision and the v16 whole-design area/energy + PE-internal timing scope).

GPT-6.3-Astra (`high`, Codex CLI 0.177.3) leads the current leaderboard with **93.15/125**. [Final scores](results/gpt-6.3-astra/summary.json)

[DS V4.1 Flash 1214](results/deepseek-v4.1-flash-1214/summary.json) (`max`, DSH CLI 0.2.2) scored **78.46/125** and earned full functionality points on T01–T09.

Details: [live leaderboard](https://dicd.easysilicon.top) · [per-task comparison & failure analysis](results/model-score-comparison.md) · [token usage](results/token-usage.md) · [result archive & dev time](results/README.md) · [PPA formula audit](results/ppa-formula-audit-20261021.json)

## Tasks

The current suite is `ic-delivery-rtl-v0.3` (pre-release `design_only`), containing **ten tasks (T01–T10)** with frozen specifications, independent evaluators, and three-seed 1 GHz ASAP7 reference baselines.

| ID | Task | IC design domain | Capabilities exercised | Time limit | Weight |
| --- | --- | --- | --- | ---: | ---: |
| T01 | [SerDes RX comma aligner](benchmark/tasks/T01/README.en.md) | Serial-link PCS & symbol sync | Cross-slice bit windows, alignment training, word assembly, lock/relock | 30 min | 3% |
| T02 | [Parameterized synchronous FIFO](benchmark/tasks/T02/README.en.md) | Stream buffering & storage | ready/valid, simultaneous push/pop, empty/full, non-power-of-two wrap | 60 min | 3% |
| T03 | [APB4 timer peripheral](benchmark/tasks/T03/README.en.md) | Register peripherals & FSMs | APB timing, byte writes, W1C, interrupts, event priorities | 90 min | 6% |
| T04 | [ready/valid round-robin arbiter](benchmark/tasks/T04/README.en.md) | Multiport flow control | Fairness, sustained contention, payload retention under backpressure | 90 min | 6% |
| T05 | [Asynchronous FIFO](benchmark/tasks/T05/README.en.md) | CDC & dual-clock buffering | Gray pointers, two-stage synchronizers, conservative flags, dual-domain reset | 120 min | 6% |
| T06 | [AXI4-Lite to APB4 bridge](benchmark/tasks/T06/README.en.md) | On-chip interconnect | Independent AW/W arrival, concurrent R/W, wait states, stalls, errors | 120 min | 10% |
| T07 | [Direct-mapped write-back cache](benchmark/tasks/T07/README.en.md) | Memory hierarchy | Tag/index, dirty replacement, write allocate, byte enables, dual-side stalls | 120 min | 10% |
| T08 | [1GbE MAC bug fix & VLAN admission](benchmark/tasks/T08/README.en.md) | Brownfield Ethernet MAC | Long-spec & large-codebase comprehension, corner-case fixes, VLAN admission | 120 min | 11% |
| T09 | [RV32I five-stage pipelined CPU](benchmark/tasks/T09/README.en.md) | Processor microarchitecture | Five-stage pipeline, forwarding/hazards, variable-latency memory, precise traps & CSRs | 120 min | 20% |
| T10 | [Multi-precision systolic matrix multiply](benchmark/tasks/T10/README.en.md) | NPU / spatial array | 256-PE systolic mesh, multi-format exact arithmetic, sustained-stream throughput | 240 min | 25% |

## Scoring and acceptance overview

| Component | Max | Core rules |
| --- | ---: | --- |
| Functionality | 50 | Independent port acceptance and automatic netlist checks (e.g., T05 CDC, T10 256-PE mesh); partial scores are kept |
| PPA | 70 | **Enabled only at 50/50 functionality**; three-seed ASAP7 1 GHz area/delay/energy normalized to reference (35/70), with continuous timing and DRC penalties |
| Completion time | 5 | Requires 50/50 functionality and PPA > 0; `5 × (1 − t / T_max)` |

Delivery-contract violations deduct up to **10 points per task**. Each task's display score is `max(0, functionality + PPA + time − deduction)` (out of 125), weighted into the suite total by the table above. Formal ranking compares functionality, PPA bucket, then completion time.

Full specifications & policies: [evaluation & ranking](benchmark/README.en.md#evaluation-and-ranking) · [delivery contract](benchmark/README.en.md#delivery) · [PPA methodology & formula](benchmark/README.en.md#ppa) · [authoritative baselines](benchmark/ppa-baselines.json) · [delivery deductions](benchmark/delivery-policy.md) · [physical runtime policy](benchmark/physical-runtime-policy.md) · [power compile budget](benchmark/power-compile-policy.md)

## Quick start

### 1. Environment setup and spec validation

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r env/requirements-spec.txt
python3 env/check_env.py --profile spec
python3 benchmark/validate_spec.py
```

See [env/README.en.md](env/README.en.md) for the full open-source EDA toolchain, pinned sources, and `--profile functional` / `--profile ppa` checks.

### 2. Evaluate an existing RTL submission

```bash
python3 evaluator/public_check.py T03 /path/to/submission     # Public DUT-port smoke test
python3 evaluator/t03_check.py /path/to/submission            # Independent functional check (--reference verifies setup)
python3 evaluator/delivery_check.py T03 /path/to/submission   # Self-test & delivery contract check
```

See [evaluator/README.en.md](evaluator/README.en.md) and [evaluator/T10_EVALUATION.md](evaluator/T10_EVALUATION.md) for all tasks, T09/T10 entry points, and PPA scoring scripts.

### 3. Run agent evaluations

Prepare an isolated single-task workspace (pass `--orfs-root` for T08–T10 to include the public EDA kit):

```bash
python3 benchmark/prepare_trial.py T03 work/trials/my-run/T03 --language en
```

For formal multi-task comparisons, use the built-in runner (container isolation, wall-clock tracking, resume, and host grading queue), supporting Codex CLI, Claude Code, Kimi CLI, ZCode CLI, and Antigravity CLI:

```bash
python3 -m benchmark.runner /path/to/local-runner.yaml --preflight-only
python3 -m benchmark.runner /path/to/local-runner.yaml
```

See [benchmark/runner/README.en.md](benchmark/runner/README.en.md) for configuration templates and isolation guarantees.

## Repository guide

| Location | Purpose |
| --- | --- |
| [benchmark/README.en.md](benchmark/README.en.md) | Shared task rules, delivery contract, acceptance, and PPA scoring |
| [benchmark/tasks/](benchmark/tasks/) | Per-task `task.md`, `README.en.md`, `acceptance.md`, `task.yaml`, and `public/` |
| [benchmark/manifest.yaml](benchmark/manifest.yaml) | Suite tasks, time/resource limits, and scoring weights |
| [benchmark/runner/](benchmark/runner/README.en.md) | Formal isolated experiment runner and CLI adapters |
| [evaluator/](evaluator/README.en.md) | Smoke tests, independent functional/structural/delivery checks, and PPA scorers |
| [Harbor T11–T20](evaluator/harbor/README.md) | [Ten standalone SKY130HD tasks](evaluator/harbor/tasks/) with solutions, simulation, formal checks and PPA scoring |
| [results/](results/README.md) | Published model summaries, per-task comparisons, and token usage |
| [env/](env/README.en.md) | Open-source toolchain installation, self-checks, and compatibility patches |
| [vendor/](vendor/README.en.md) | ASAP7 platform, provenance, licenses, and file hashes |

## License and provenance

Repository-owned code and documentation use [Apache-2.0](LICENSE). Third-party materials (ACT4, ASAP7, starter RTL) retain their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [sources.lock.yaml](benchmark/sources.lock.yaml). This benchmark evaluates digital RTL delivery and relative PPA on a public predictive process and does not claim fabrication signoff or formal RISC-V/Ethernet certification.
