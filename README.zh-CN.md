# 数字 IC 设计基准 · Harbor V1

[English](README.md) · [十道题目](benchmark/tasks/README.md) · [EDA 镜像](env/harbor/README.md)

本分支提供十道用于 Harbor 训练的 RTL 设计与验证题。每题包含中英文题面、公开测试、示例答卷和独立验收器。Benchmark 开发工具和已发布成绩见 [main 分支](https://github.com/EasySilicon/DigitalICDesignBenchmark/tree/main)。

## 快速开始

在 Linux x86-64 上准备 Python 3.12、Docker BuildKit 和 Docker Compose v2。每个试验需提供 16 个 CPU 和 40 GiB 内存。在仓库根目录执行以下命令。

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install 'harbor==0.30.0'
docker build -f env/harbor/Dockerfile.full_setup -t dicd/eda:v1 .
harbor run -p benchmark/tasks/T02 -a nop --jobs-dir ../dicd-work/harbor
```

构建镜像时会联网下载并安装 EDA 工具。T02 空答卷预期 **reward 为 0，异常数为 0**。要验证示例答卷和完整评分流程，可运行 T01 的 oracle。物理评估耗时较长。

```bash
harbor run -p benchmark/tasks/T01 -a oracle --jobs-dir ../dicd-work/harbor
```

## 用于训练

在各 Docker 节点部署同一份 `dicd/eda:v1` 镜像。将任意一个完整的[题目目录](benchmark/tasks/)复制到节点，将其路径传给 `harbor run -p` 即可。接入自有 Agent 时，将 `-a oracle` 换为 `-a module:Class -m MODEL`。答题工作区断网，模型推理在工作区外进行。

| 题目文件 | 用途 |
| --- | --- |
| `task.toml` | 镜像、资源限制、时限与答卷收取方式 |
| `instruction.md` | 默认英文题面。使用中文时，在题目副本中用 `instruction.zh-CN.md` 覆盖它。 |
| `environment/` | 公开工作区、冒烟测试和题目提供的初始 RTL |
| `solution/` | 由 oracle 安装的示例答卷 |
| `tests/test.sh` | Harbor 在独立验收容器中调用的入口 |
| `tests/trusted/` | 交付检查、隐藏功能测试、PPA 测量与计分程序 |

答题 Agent 只接收题面和公开工作区。请保持 `solution/` 和 `tests/` 对它不可见，分发题目时保留脚本的可执行权限。

## 奖励与输出

Harbor 的 **reward = 最终得分 / 125**。功能、PPA、完成时间分别占 50、70、5 分，交付缺陷最多扣 10 分。功能满分才有资格评估 PPA，PPA 得分为正才能获得时间分。物理评估采用 ASAP7 和三个布局布线种子。T10 的面积和能耗覆盖全设计，时序只计单个 PE 内部路径。

每次试验中，`artifacts/dicd-answer/` 保存答卷，`verifier/report.json` 保存分项成绩，`result.json` 的 `verifier_result.rewards.reward` 保存奖励。计时从工作区就绪到开始收卷，验收时间不计入。发生异常、收卷不完整或交付问题归因未定的试验应从训练数据中排除。

[许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
