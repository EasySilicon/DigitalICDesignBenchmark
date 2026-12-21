# Digital IC Design Benchmark · Harbor V1

[简体中文](README.zh-CN.md) · [Ten tasks](benchmark/tasks/README.md) · [EDA image](env/harbor/README.md)

This branch packages ten RTL design and verification tasks for training with Harbor. Each task includes an English instruction, a Chinese translation, public tests, an example solution and an independent verifier. The [main branch](https://github.com/EasySilicon/DigitalICDesignBenchmark/tree/main) hosts the benchmark development tools and published results.

## Quick start

Use Python 3.12, Docker BuildKit and Docker Compose v2 on Linux x86-64. Allow 16 CPUs and 40 GiB of memory per trial. Run from the repository root.

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install 'harbor==0.30.0'
docker build -f env/harbor/Dockerfile.full_setup -t dicd/eda:v1 .
harbor run -p benchmark/tasks/T02 -a nop --jobs-dir ../dicd-work/harbor
```

The build downloads and installs the EDA tools. The empty T02 trial should finish with reward **0** and **0 exceptions**. To exercise a solution and the full scoring flow, run the T01 oracle. Physical evaluation can take much longer than the empty trial.

```bash
harbor run -p benchmark/tasks/T01 -a oracle --jobs-dir ../dicd-work/harbor
```

## Training

Install the same `dicd/eda:v1` image on every Docker worker. Copy any complete [task directory](benchmark/tasks/) to a worker and pass its path to `harbor run -p`. For your own agent, replace `-a oracle` with `-a module:Class -m MODEL`. The workspace is offline. Run model inference outside it.

| Task files | Purpose |
| --- | --- |
| `task.toml` | Image, resource limits, deadline and submission collection |
| `instruction.md` | Agent prompt. For Chinese, copy `instruction.zh-CN.md` over it in a separate task copy. |
| `environment/` | Public workspace, smoke tests and any starter RTL |
| `solution/` | Example answer installed by the oracle agent |
| `tests/test.sh` | Harbor entry point in the separate verifier container |
| `tests/trusted/` | Submission checks, hidden functional tests, PPA measurements and scoring |

Give the agent only the instruction and public workspace. Keep `solution/` and `tests/` outside its view. Preserve executable file modes when transferring tasks.

## Reward

Harbor records **reward = final score / 125**. Functionality contributes up to 50 points, power, performance and area (PPA) up to 70, and completion time up to 5. Delivery defects can deduct up to 10 points. PPA requires full functional credit. Time credit requires a positive PPA score. The verifier uses three ASAP7 layout seeds. T10 measures whole-design area and energy with timing inside a single PE.

Each trial stores the submission in `artifacts/dicd-answer/`, the breakdown in `verifier/report.json` and the reward in `result.json` under `verifier_result.rewards.reward`. The clock runs from workspace readiness to submission collection and excludes verification. Exclude trials with exceptions, incomplete collections or unresolved delivery attribution from training.

[License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
