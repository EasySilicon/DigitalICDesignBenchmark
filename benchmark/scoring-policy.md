# 交付与评分政策

## 交付契约扣分规则

本规则适用于 T01–T10。交付物不符合任务规定时，在功能、PPA 和时间分之和上额外扣分，**每题最多扣 10 分**，扣后总分最低为 0。

| 交付情况 | 额外扣分 |
| --- | ---: |
| 交付符合契约 | 0 分 |
| 单项交付物缺失，或一处由候选自身造成的运行错误 | 5 分 |
| 缺少两项及以上交付物 | 10 分 |
| 两个不同的交付错误，包括缺件与另一处独立错误同时存在 | 10 分 |

交付检查须列出全部缺件，并记录不同错误的根因和归因依据。同一根因导致的重复失败及其连带现象只计一次；缺少整个目录时，不把其下随之缺失的文件重复计为缺件。工具缺失、评测器缺陷等基础设施故障不扣分；归因不明时保留独立验收分量，交付扣分和总分暂不定案。

交付清单为任务约定的 RTL 与 `rtl/files.f`、`verif/`、可执行 `run.sh`、真实生成的 `results.json` 和 `README.md`。清单是否齐全以最终提交为准；自检复跑仍须清除旧构建产物和旧结果，验证提交能够重新生成有效结果。无论候选是否主动宣布完成，都检查最终提交。

T09 同样使用通用自检交付契约。ELF 装载、执行状态判定及逐指令记录由评测方独立完成。

功能、PPA、时间仍独立计算；交付扣分不抹掉这些分量。单纯的 RTL 功能不通过或物理实现失败按对应分量的规则计分，不额外算作交付错误。交付错误已扣满 10 分后不再叠加。

`显示总分 = max(0, 功能分 + PPA分 + 时间分 − 交付扣分)`。

现行评分入口为 `evaluator/score_with_power_budget.py`，交付检查报告通过 `delivery_assessment` 输入评分器；`evaluator/score_run.py` 保留历史计算规则，用于复现旧结果。采用新规则须在报告中记录 `delivery_penalty_policy=delivery-contract-cap10-v1`，不自动改写历史成绩。

## Delivery-contract deductions

This policy applies to T01–T10. Deduct **5 points** for one missing deliverable or one candidate-caused execution error; deduct **10 points** for two or more missing deliverables, or two distinct delivery errors, including a missing item plus an independent error. Deductions are capped at **10 points per task**. The display total is `max(0, functionality + PPA + time − delivery deduction)`; earned component scores remain unchanged.

Inventory all required deliverables in the final submission, whether or not the candidate declared completion. Count repeated failures and downstream symptoms of one root cause once. An absent directory and its absent children do not count separately. Infrastructure faults incur no deduction; unresolved attribution leaves the deduction and display total pending. Functional or physical failures alone affect their own components and do not automatically count as delivery errors. Clean replay must regenerate valid results rather than reuse existing build products or results.

T09 uses the same generic self-test contract. The evaluator independently loads ELF programs, determines execution status and captures instruction traces.

Use `evaluator/score_with_power_budget.py` with the checker's `delivery_assessment`, and record `delivery_penalty_policy=delivery-contract-cap10-v1`. Historical scores are preserved; `evaluator/score_run.py` retains their original calculation.

## 物理评估时限与超时判分

评测方物理实现流程按题目设置每个布局种子的墙钟时限：**T01–T09 为 3,600 秒（60 分钟），T10 为 7,200 秒（120 分钟）**。从该种子开始综合起，累计计算综合、布局、时钟树、布线、寄生提取及最终报告的时间，不按阶段重新计时；排队和模型开发时间不计入。三个种子为 11、29、47，分别计时并串行评估。T10 仅放宽评测方物理实现时间，40 GiB 内存上限、模型开发时限及功耗仿真编译时限均不改变。

达到时限后终止该种子的全部工具进程，保存日志、已有产物和 `physical_budget.json`。继续评估其余种子，不自动重跑超时种子，也不重置其计时。

### 使用已取得的结果

超时不直接清零整题。对已完成物理实现、通过测量来源检查并取得正式活动功耗的种子，沿用现有 PPA 公式：面积、延迟和每次有效操作能量取这些种子的中位数，建立/保持裕量取最差值，DRC 数取最大值。只有一组有效结果时使用这一组，有两组时使用这两组；记录实际参与判分的种子和超时种子，不补造缺失结果。

尚未完成布线或缺少正式功耗的中间报告照常保留，但不作为完整 PPA 测量。没有任何有效结果时，PPA 分和时间分计 0；功能分与交付扣分保留。有有效结果且 PPA 分大于 0 时，时间分仍依据原模型开发用时计算，评测排队和物理评估耗时不计入模型开发用时。

功耗仿真编译另执行[独立编译预算](#所有题目的功耗仿真编译时限)：T01–T09 每种子累计 20 分钟、T10 40 分钟，其超时处理不变。普通工具错误、缺失依赖和无效记录须归因，不能伪装成时间超限或有效测量。已公布的历史成绩不因新增时限自动改写。

### 验收器入口

- `evaluator/route_with_slang.py` 调用的 `ppa_probe.py` 对 T01–T09 的完整综合至最终报告命令执行时限。
- `evaluator/t10_physical_with_slang.py` 调用的 `run_t10_candidate_40g.py` 对 T10 单 PE 流程执行每种子 7,200 秒时限，并终止对应 systemd scope 中的所有进程。
- `aggregate_with_power_budget.py` 接受 `--physical-record`，收集三个种子的终态记录；只汇总已完成种子的路线和正式功耗记录。
- `score_with_power_budget.py` 校验候选源码、种子、时限、终止记录、物理参数和功耗编译记录，再按有效种子判分。没有时限记录的缺失种子不能按本规则跳过。

规则标识：T01–T09 使用 `physical-wall-3600s-retain-results-v1`，T10 使用 `physical-wall-7200s-retain-results-v1`。本规则只限制评测方物理评估；模型开发阶段自行调用 EDA 仍受原任务开发时限约束。旧成绩继续保留其运行时实际采用的历史规则标识，不自动改写。

## 所有题目的功耗仿真编译时限

新候选评估按任务选择编译预算：

| 任务 | 每布局种子累计预算 | 政策 ID |
| --- | ---: | --- |
| T01–T09 | **1,200 秒（20 分钟）** | `power-compile-wall-1200s-v1` |
| T10 | **2,400 秒（40 分钟）** | `power-compile-wall-2400s-v2` |

- 每个种子的全部编译步骤共用该种子的一次累计墙钟预算，种子之间分别计时。
  预算覆盖分层规划、全部模块的 Verilator 代码生成、C++ 编译、链接和
  SAIF 运行库构建；多条命令共用一次预算，不能逐模块或逐命令重置。
- 超时即终止本次编译及其子进程，保留日志和 `power_compile.json`。
  任一种子超时，该题的 **PPA 分与耗时加分均为 0**，已验证的功能分保留；
  交付扣分仍按原规则计算。之后不再继续运行该提交剩余种子的功耗流程。
- 时限只约束收集功耗所需的编译，不包含综合、布局布线、工作负载仿真或
  OpenROAD 功耗计算，也不修改独立功能测试本身的编译/仿真时限。
- 缺工具、环境错误、普通编译报错、记录缺失或校验不通过，不计作编译超时。
  只有评测方生成、与任务、候选哈希及布局种子匹配的超时记录才可触发判零。

### 当前候选入口

T01–T07、T09 使用统一入口，原 `ppa_power_probe.py` 的其余参数原样转发：

```bash
python3 evaluator/power_probe_with_budget.py \
  --task T01 --candidate-source-sha256 <评测方计算的RTL哈希> --layout-seed 11 \
  --flow-result-dir <该种子的布线结果目录> --output-dir <功耗输出目录> \
  --vectors <向量文件> --case-count <数量> --testbench <评测方testbench> \
  --seed <工作负载种子>
```

T08 使用同一入口的 `--task T08` 分支，转发 `t08_power_probe.py` 的参数，
包括 `--sram-route`。`grade_t08_candidate_ppa.py` 已默认调用该入口；其隔离交付自检通过
`--runner-config` 读取与正式启动器相同的工具镜像和挂载配置，不再依赖历史模型启动脚本。

T10 的 `t10_candidate_power.py` 和串行评分调度器直接使用同一个预算实现。
统一入口也支持 `--task T10 --model-dir <候选评估目录> --orfs <ORFS目录>`；
此时 `--output-dir` 必须是该候选的 `activity_seed11/29/47`，且哈希必须匹配
目录中保留的原始提交。单 PE 测量与完整 DUT 的功能、吞吐和活动覆盖要求不变。

T01–T09 的新候选先通过 `aggregate_with_power_budget.py` 汇总物理、功耗和
编译记录，再通过 `score_with_power_budget.py` 评分。前者与旧聚合入口的
`TASK SUBMISSION --pair ROUTE_JSON POWER_JSON` 参数一致；编译超时时，即使
尚未生成功耗结果，也能根据同目录的 `power_compile.json` 汇总为判零记录。

```bash
python3 evaluator/score_with_power_budget.py --results <评测方评分输入.json>
```

评分输入沿用原有字段，另带 `candidate_source_sha256` 和
`power_compile_records`（读取各种子的 `power_compile.json` 后组成的列表）。
任何有效超时记录触发判零；正向 PPA 计分必须有种子 11/29/47 的成功编译记录，
T01–T09 的每条当前编译记录均不超过 1,200 秒，T10 不超过 2,400 秒。T10 的现行调度和发布入口单独校验相同记录。

T09 同时运行功能验收并计分时，使用 `check_t09_with_power_budget.py`，
其余参数与冻结功能入口一致，另用可重复的 `--power-compile-record` 传入记录。
没有功耗测量时可以只评功能；正向 PPA 计分不能省略三种子的编译记录。

T10 的两个候选调度入口均会在编译超时后停止该提交的剩余功耗种子。
当前评分与发布默认要求成功编译记录；只有显式指定 `--legacy-replay`
才能核验政策生效前的旧测量。历史重算工具保留旧记录的原政策；发现新政策
标记或编译记录时，必须校验并保留它们，不能把超时的 PPA/耗时加分重新加回。

### 与冻结材料和历史成绩的关系

旧 `ppa_power_probe.py`、`t08_power_probe.py`、`score_run.py` 和
`t10_backend/v1/` 保持字节不变，用于复现其哈希绑定的历史参考基线；
它们不是新候选评估的无时限替代入口。统一外层控制不会修改工作负载、
标准单元模型、仿真语义或旧测量数据。

历史运行按其原始政策 ID、预算和来源记录解释。已保存的 2,400 秒记录不被重新标成 1,200 秒，反之亦然；新编译由共享预算模块按任务选择时限。
