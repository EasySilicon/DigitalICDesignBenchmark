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

## 已测模型与结果

[![模型加权总分榜单](results/model-score-leaderboard.svg)](https://dicd.easysilicon.top)

已测 22 个模型，图中展示其中 21 个的 T01–T10 加权显示总分（满分 125，已计入交付扣分；T10 采用严格 V1 数值精度与 v16 全设计面积/能耗 + PE 内部时序口径）。

GPT-6.3-Astra（`high`，Codex CLI 0.177.3）以 **93.15/125** 位列当前榜单第一。[逐题成绩](results/gpt-6.3-astra/summary.json)

[DS V4.1 Flash 1214](results/deepseek-v4.1-flash-1214/summary.json)（`max`，DSH CLI 0.2.2）加权总分为 **78.46/125**，T01–T09 均获功能满分。

详细数据：[在线交互榜单](https://dicd.easysilicon.top) · [逐题对比与失分分析](results/model-score-comparison.md) · [Token 用量统计](results/token-usage.md) · [结果归档与开发耗时](results/README.md) · [PPA 公式审计](results/ppa-formula-audit-20261021.json)

## 题目总览

当前套件为 `ic-delivery-rtl-v0.3`（预发布 `design_only`），包含 **T01–T10 十道题**，所有题面、独立验收与三种子 1 GHz ASAP7 参考基线均已就绪。

| ID | 任务 | 主要 IC 设计领域 | 重点考察能力 | 开发时限 | 权重 |
| --- | --- | --- | --- | ---: | ---: |
| T01 | [SerDes RX 逗号对齐器](benchmark/tasks/T01/task.md) | 串行链路 PCS 与符号同步 | 跨切片比特窗口、对齐训练、字重组、失锁/重锁 | 30 分钟 | 3% |
| T02 | [参数化同步 FIFO](benchmark/tasks/T02/task.md) | 流式缓冲与存储 | 就绪/有效、同拍读写、空满边界、非 2 次幂回绕 | 60 分钟 | 3% |
| T03 | [APB4 定时器外设](benchmark/tasks/T03/task.md) | 寄存器外设与控制状态机 | APB 时序、字节写、W1C、中断和事件优先级 | 90 分钟 | 6% |
| T04 | [就绪/有效轮询仲裁器](benchmark/tasks/T04/task.md) | 多端口流控与资源调度 | 公平性、持续竞争、背压下数据保持、参数化 | 90 分钟 | 6% |
| T05 | [异步 FIFO](benchmark/tasks/T05/task.md) | 跨时钟域、双时钟缓冲与复位 | 格雷码指针、双级同步、保守空满判断、跨域恢复 | 120 分钟 | 6% |
| T06 | [AXI4-Lite 到 APB4 桥](benchmark/tasks/T06/task.md) | 片上互连与协议转换 | AW/W 解耦、读写并发、等待、响应背压和错误映射 | 120 分钟 | 10% |
| T07 | [直接映射写回数据缓存](benchmark/tasks/T07/task.md) | 存储层次 | 标签/索引、脏行替换、写分配、字节使能、双侧背压 | 120 分钟 | 10% |
| T08 | [1GbE MAC 缺陷修复与 VLAN 准入](benchmark/tasks/T08/task.md) | 存量以太网 MAC | 长规格理解、存量代码上下文理解、边界修复、VLAN 准入 | 120 分钟 | 11% |
| T09 | [RV32I 五级流水线 CPU](benchmark/tasks/T09/task.md) | 处理器微架构 | 五级流水线、旁路与冒险、可变等待存储、精确异常与 CSR | 120 分钟 | 20% |
| T10 | [多精度脉动阵列矩阵乘法](benchmark/tasks/T10/task.md) | NPU / 空间阵列 | 256-PE 真实脉动结构、多格式精确数值、持续流吞吐与背压 | 240 分钟 | 25% |

## 评分与验收概览

| 指标 | 上限 | 核心规则 |
| --- | ---: | --- |
| 功能正确性 | 50 | 评测方独立端口验收与自动结构检查（如 T05 CDC、T10 256-PE 网格）；未满 50 分保留已得功能分 |
| PPA | 70 | **仅功能满 50 分后启用**；ASAP7 1 GHz 三种子实测面积/延迟/能耗，相对参考归一（参考为 35 分），含时序与 DRC 连续惩罚 |
| 完成时间 | 5 | 功能满 50 分且 PPA > 0 时启用；`5 × (1 − t / T_max)` |

交付物不满足提交契约时额外扣分，**每题最多扣 10 分**；单题显示分 `max(0, 功能 + PPA + 时间 − 交付扣分)`（满分 125），套题按上表权重加权求和。正式排序依次比较功能分、PPA 分档和完成时间。

完整规范与政策：[评测与评分方法](benchmark/README.md#评测与评分方法) · [验证与交付契约](benchmark/README.md#验证与交付契约) · [PPA 测量与公式](benchmark/README.md#ppa-测量与评分) · [权威参考基线](benchmark/ppa-baselines.json) · [交付扣分规则](benchmark/delivery-policy.md) · [物理评估时限](benchmark/physical-runtime-policy.md) · [功耗编译时限](benchmark/power-compile-policy.md)

## 快速开始

### 1. 环境准备与规范校验

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r env/requirements-spec.txt
python3 env/check_env.py --profile spec
python3 benchmark/validate_spec.py
```

完整 EDA 工具链安装、锁定版本与环境自检（`--profile functional` / `--profile ppa`）见 [env/README.md](env/README.md)。

### 2. 验收已有 RTL 提交

```bash
python3 evaluator/public_check.py T03 /path/to/submission     # 公开端口冒烟
python3 evaluator/t03_check.py /path/to/submission            # 独立功能验收（可用 --reference 校验环境）
python3 evaluator/delivery_check.py T03 /path/to/submission   # 自检入口与交付检查
```

全部任务验收、T09/T10 专用入口与 PPA 评分脚本见 [evaluator/README.md](evaluator/README.md) 和 [evaluator/T10_EVALUATION.md](evaluator/T10_EVALUATION.md)。

### 3. 运行 Agent 评测

准备单题隔离工作区（T08–T10 可附加 `--orfs-root` 配发公开 EDA 工具包）：

```bash
python3 benchmark/prepare_trial.py T03 work/trials/my-run/T03
```

正式多题横评请使用内置启动器（统一处理容器隔离、计时、断点恢复与主机评分队列），支持 Codex CLI、Claude Code、Kimi CLI、ZCode CLI 与 Antigravity CLI：

```bash
python3 -m benchmark.runner /path/to/local-runner.yaml --preflight-only
python3 -m benchmark.runner /path/to/local-runner.yaml
```

配置模板与隔离约束见 [benchmark/runner/README.md](benchmark/runner/README.md)。

## 目录与规范入口

| 位置 | 用途 |
| --- | --- |
| [benchmark/README.md](benchmark/README.md) | 跨题规则、交付契约、独立验收与 PPA 评分方法 |
| [benchmark/tasks/](benchmark/tasks/) | 各题 `task.md`、`acceptance.md`、`task.yaml` 与 `public/` |
| [benchmark/manifest.yaml](benchmark/manifest.yaml) | 任务列表、时限、资源与计分配置 |
| [benchmark/runner/](benchmark/runner/README.md) | 正式隔离试验启动器与各 CLI 适配器 |
| [evaluator/](evaluator/README.md) | 公开冒烟、独立功能/结构/交付验收与 PPA 评分工具 |
| [Harbor T11–T20](evaluator/harbor/README.md) | [十道可独立运行的 SKY130HD 题目](evaluator/harbor/tasks/)，含黄金 RTL、仿真、形式化验证和 PPA 评分 |
| [results/](results/README.md) | 模型成绩汇总、逐题对比与 Token 用量 |
| [env/](env/README.md) | 开源工具链安装、自检与兼容补丁 |
| [vendor/](vendor/README.md) | ASAP7 工艺库、来源、许可证与哈希校验 |

## 许可证与来源

本仓库自有代码与文档采用 [Apache-2.0](LICENSE)。ACT4、ASAP7 及存量起点代码等第三方材料适用各自许可证，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [sources.lock.yaml](benchmark/sources.lock.yaml)。本 benchmark 评估数字 RTL 交付与公开预测工艺上的相对 PPA，不声称真实流片签核或正式 RISC-V / 以太网认证。
