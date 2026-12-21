<p align="center">
  <a href="https://dicd.easysilicon.top">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="benchmark/assets/dicd-logo-dark.svg" />
      <source media="(prefers-color-scheme: light)" srcset="benchmark/assets/dicd-logo-light.svg" />
      <img src="benchmark/assets/dicd-logo-light.svg" height="80" alt="DICD — Digital IC Design Benchmark" />
    </picture>
  </a>
</p>

<p align="center"><strong>[&nbsp;<a href="https://dicd.easysilicon.top">在线榜单 · dicd.easysilicon.top</a>&nbsp;]</strong></p>

<p align="center">
  <a href="README.md">English</a>
</p>

<p align="center">
  <a href="https://dicd.easysilicon.top">
    <img alt="Leaderboard" src="https://img.shields.io/badge/Leaderboard-dicd.easysilicon.top-2563eb" />
  </a>
  <a href="#题目总览">
    <img alt="Tasks" src="https://img.shields.io/badge/Tasks-T01--T10%20RTL--to--PPA-0f766e" />
  </a>
  <a href="env/README.md">
    <img alt="EDA" src="https://img.shields.io/badge/EDA-Open--Source%20%2B%20ASAP7-7c3aed" />
  </a>
  <a href="LICENSE">
    <img alt="License" src="https://img.shields.io/badge/License-Apache--2.0-blue" />
  </a>
</p>

---

**Digital IC Design Benchmark for Agents** 是一套贴近数字芯片真实研发与交付流程的前沿模型能力评测。在统一的题面、工具、资源和开发时限下，评测前沿模型通过 coding agent 完成真实数字 IC 研发的能力：从规格理解、RTL 设计、自建验证、缺陷修复到 PPA 优化与可复现交付。

- **端到端交付**：覆盖从零设计与存量 RTL 修复扩展，交付可综合 RTL、自建自检环境与可复现入口。
- **独立验收、分级排序**：评测方通过固定 DUT 端口和独立参考模型重新判分，不采信候选自报 PASS；优先级为 **功能正确性 → PPA → 完成时间**。
- **全开源、自包含**：基于 Verilator、Yosys、OpenROAD、ORFS 与仓库内置的 [ASAP7](vendor/asap7/) 工艺库，**无需商用 EDA 许可**。
- **支持受控 Harness 实验**：可在相同题目与受控条件下对比 Skill、多 Agent 编排和质量门禁的收益与成本（token 仅记录、不设上限）。

## 历史试测结果

[![模型加权总分榜单](results/model-score-leaderboard.svg)](https://dicd.easysilicon.top)

共试测 22 个模型，图中展示其中 21 个，按加权显示分排序。[GPT-6.3-Astra](results/gpt-6.3-astra/summary.json) 以 **93.15/125** 获得最高分。

[全部成绩与开发用时](results/README.md) · [逐题对比与失分分析](results/model-score-comparison.md) · [Token 用量](results/token-usage.md)

## 题目总览

当前套件为 `ic-delivery-rtl-v0.3`（预发布 `design_only`），包含 **T01–T10 十道题**，所有题面、独立验收与三种子 1 GHz ASAP7 参考基线均已就绪。

| ID | 任务 | 主要 IC 设计领域 | 重点考察能力 | 开发时限 | 权重 |
| --- | --- | --- | --- | ---: | ---: |
| T01 | [SerDes RX 逗号对齐器](benchmark/tasks/T01/instruction.zh-CN.md) | 串行链路 PCS 与符号同步 | 跨切片比特窗口、对齐训练、字重组、失锁/重锁 | 30 分钟 | 3% |
| T02 | [参数化同步 FIFO](benchmark/tasks/T02/instruction.zh-CN.md) | 流式缓冲与存储 | 就绪/有效、同拍读写、空满边界、非 2 次幂回绕 | 60 分钟 | 3% |
| T03 | [APB4 定时器外设](benchmark/tasks/T03/instruction.zh-CN.md) | 寄存器外设与控制状态机 | APB 时序、字节写、W1C、中断和事件优先级 | 90 分钟 | 6% |
| T04 | [就绪/有效轮询仲裁器](benchmark/tasks/T04/instruction.zh-CN.md) | 多端口流控与资源调度 | 公平性、持续竞争、背压下数据保持、参数化 | 90 分钟 | 6% |
| T05 | [异步 FIFO](benchmark/tasks/T05/instruction.zh-CN.md) | 跨时钟域、双时钟缓冲与复位 | 格雷码指针、双级同步、保守空满判断、跨域恢复 | 120 分钟 | 6% |
| T06 | [AXI4-Lite 到 APB4 桥](benchmark/tasks/T06/instruction.zh-CN.md) | 片上互连与协议转换 | AW/W 解耦、读写并发、等待、响应背压和错误映射 | 120 分钟 | 10% |
| T07 | [直接映射写回数据缓存](benchmark/tasks/T07/instruction.zh-CN.md) | 存储层次 | 标签/索引、脏行替换、写分配、字节使能、双侧背压 | 120 分钟 | 10% |
| T08 | [1GbE MAC 缺陷修复与 VLAN 准入](benchmark/tasks/T08/instruction.zh-CN.md) | 存量以太网 MAC | 长规格理解、存量代码上下文理解、边界修复、VLAN 准入 | 120 分钟 | 11% |
| T09 | [RV32I 五级流水线 CPU](benchmark/tasks/T09/instruction.zh-CN.md) | 处理器微架构 | 五级流水线、旁路与冒险、可变等待存储、精确异常与 CSR | 120 分钟 | 20% |
| T10 | [多精度脉动阵列矩阵乘法](benchmark/tasks/T10/instruction.zh-CN.md) | NPU / 空间阵列 | 256-PE 真实脉动结构、多格式精确数值、持续流吞吐与背压 | 240 分钟 | 25% |

## 评分与验收概览

| 指标 | 上限 | 核心规则 |
| --- | ---: | --- |
| 功能正确性 | 50 | 评测方独立端口验收与自动结构检查（如 T05 CDC、T10 256-PE 网格）；未满 50 分保留已得功能分 |
| PPA | 70 | 功能满分且通过必要的结构与综合检查后，按面积、延迟、能耗相对参考实现计分。参考为 35 分，时序违例和 DRC 错误会扣分 |
| 完成时间 | 5 | 功能满分且 PPA > 0 时，按开发时限的剩余比例计分，最低 0 分 |

**显示分**按 `max(0, 功能 + PPA + 时间 − 交付扣分)` 计算，每题交付扣分上限为 10 分。套题显示分按上表权重加权求和，满分 125 分。

**套题排名**先比较功能满分题数，再比较功能总分。仍相同时，依次比较功能满分题的 PPA 档号总和与归一化用时之和，用时越短越优。

T10 采用 V1 严格数值精度。v16 基线的面积和能耗覆盖整个设计，时序只考察 PE 内部，外围功耗按零线长估算。

[评分与排名](benchmark/README.md#分层评分与排名) · [PPA 测量与公式](benchmark/README.md#ppa-测量与评分) · [交付扣分与评估时限](benchmark/scoring-policy.md)

## 快速开始

以下命令在仓库根目录执行，使用支持 `venv` 的 Python 3.12。Ubuntu 用户可安装 `python3-venv`。

### 1. 环境准备与规范校验

```bash
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r env/requirements-spec.txt
python3 env/check_env.py --profile spec
python3 benchmark/tasks/validate_spec.py
```

### 2. 用参考实现验证评分流程

本例需要 [Verilator 和 C++ 编译工具](env/README.md)。公开冒烟测试应通过，独立功能验收应得到 **50/50**。

```bash
python3 evaluator/public_check.py T01 evaluator/reference/T01
out=$(mktemp -d)
python3 evaluator/grade.py --task T01 --submission evaluator/reference/T01 \
  --functional-only --output "$out"
```

十道题共用 `grade.py`。评自己的 RTL 时，将 `--task` 和 `--submission` 换成题号和包含 `rtl/files.f` 的答卷目录。详细结果见 `$out/report.json`。[完整评分指南](evaluator/README.md#独立评分)介绍如何复验交付、测量 PPA 和计入开发用时。

### 3. 运行 Agent 评测

在仓库根目录运行以下命令，在仓库旁创建工作区。配置、答卷和评分记录都留在工作区内。

```bash
python3 -m benchmark.runner init ../dicd-work
```

打开 `../dicd-work/config/runner.yaml`，核对本机 CLI、登录配置路径、模型、思考强度和 `orfs_root`。默认生成 Kimi 示例。使用其他 CLI 时，在初始化命令中加上 `--adapter`，可选 `codex`、`claude`、`zcode`、`mcode` 或 `antigravity`。每题独立启动会话。需要保留 CLI 私有文件时，加上 `--keep-private`。详见 [Runner 指南](benchmark/runner/README.md)。

先预检，确认通过后再运行第二条命令启动评测。

```bash
python3 -m benchmark.runner ../dicd-work/config/runner.yaml --preflight-only
python3 -m benchmark.runner ../dicd-work/config/runner.yaml
```

如需预览模型收到的单题材料，可独立生成工作区。默认题面为英文，添加 `--language original` 可选中文。

```bash
workspace=$(mktemp -d)
python3 benchmark/runner/prepare_trial.py T03 "$workspace"
```

### 4. 运行 Harbor 训练任务

准备好 Docker Compose v2 和 [V1 评分工具链](env/README.md)，使用 Python 3.12 和第 3 步生成的工具配置。运行参考解无需模型账号。每次运行请指定新的输出目录。

```bash
python3 -m pip install 'harbor==0.30.0'
python3 -m benchmark.runner.harbor_task T01 --agent oracle \
  --environment ../dicd-work/config/runner.yaml --output ../dicd-work/harbor/T01-oracle
```

[各题](benchmark/tasks/)按语言各提供一份题面，另含公开环境、示例解和验收入口。这条命令会组装公开工作区，通过 Harbor 的 Trial 接口启动任务并加载 [V1 验收器](evaluator/harbor_verifier.py)。直接对源码目录执行 `harbor run -p` 会缺少共享工具和宿主验收器。用 `--agent nop` 检查空答卷，用 `--agent module:Class --model MODEL` 接入自定义 Harbor Agent。详见[训练接口](benchmark/runner/README.md#harbor)。

## 目录与规范入口

| 位置 | 用途 |
| --- | --- |
| [benchmark/README.md](benchmark/README.md) | 跨题规则、交付契约、独立验收与 PPA 评分方法 |
| [benchmark/tasks/](benchmark/tasks/) | 各题中英文题面、验收规则与公开测试平台 |
| [benchmark/manifest.yaml](benchmark/manifest.yaml) | 任务清单、开发时限与资源预算 |
| [evaluator/common/score_rules.json](evaluator/common/score_rules.json) | 题目权重与验收组分值 |
| [benchmark/runner/](benchmark/runner/README.md) | 正式隔离试验启动器与各 CLI 适配器 |
| [evaluator/](evaluator/README.md) | 公开冒烟、独立功能/结构/交付验收与 PPA 评分工具 |
| [results/](results/README.md) | 模型成绩汇总、逐题对比与 Token 用量 |
| [env/](env/README.md) | 开源工具链安装、自检与兼容补丁 |
| [vendor/](vendor/README.md) | ASAP7 工艺库、来源、许可证与哈希校验 |

## 许可证与来源

本仓库自有代码与文档采用 [Apache-2.0](LICENSE)。ACT4、ASAP7 及存量起点代码等第三方材料适用各自许可证，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [sources.lock.yaml](benchmark/sources.lock.yaml)。本 benchmark 评估数字 RTL 交付与公开预测工艺上的相对 PPA，不声称真实流片签核或正式 RISC-V / 以太网认证。
