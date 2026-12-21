# 验收与评分

[English](README.en.md)

在仓库根目录运行以下命令。十道题共用 [grade.py](grade.py)，答卷根目录应包含 `rtl/files.f` 及其中列出的 RTL。独立评分只需要答卷和相应的[工具环境](../env/README.md)，无需模型账号。

| 目的 | 入口 | 使用的材料 |
| --- | --- | --- |
| 快速检查接口与基本行为 | [public_check.py](public_check.py) | 题目公开的测试平台，答题工作区也能运行 |
| 只评功能 | `grade.py --submission … --functional-only` | 当前检出的独立验收器，跳过交付复验、PPA 和时间分 |
| 完整评分或重评历史答卷 | `grade.py --submission …` | 当前检出的验收器、评分规则与参考基线 |
| 按原试验配置评分 | `grade.py --config …` | 原 Runner 配置、试验目录和冻结快照 |

## 独立评分

安装 Verilator 和 [Python 依赖](../env/requirements-spec.txt) 后，可用 T01 参考实现检查本机环境。公开冒烟只报告测试结果，独立验收按组计分。

```bash
python3 evaluator/public_check.py T01 evaluator/reference/T01
out=$(mktemp -d)
python3 evaluator/grade.py --task T01 --submission evaluator/reference/T01 \
  --functional-only --output "$out"
cat "$out/report.json"
```

评阅自己的答卷时，将 `--submission` 换成答卷目录，例如旧场次的 `tasks/T01/submission`。每次使用新的或空的输出目录，放在仓库和答卷之外。只评功能时无需指定耗时或物理参数。

完整评分先在断网容器中复验交付，再独立检查功能。功能满分且满足该题资格条件后才运行物理测量。准备好 Docker、主机 EDA 工具和 OpenROAD-flow-scripts（ORFS）后，可直接指定工具路径与全机共享的物理评分锁。

```bash
python3 evaluator/grade.py --task T01 --submission /data/answer \
  --orfs-root /opt/OpenROAD-flow-scripts --lock /scratch/physical-grade.lock \
  --elapsed-seconds 900 --output /scratch/t01-full
```

也可用 `--environment /data/tools.yaml` 提供[示例配置](../benchmark/runner/runner.example.yaml)中的 `orfs_root`、`image`、`tool_path`、`readonly_mounts`、`grader.lock` 和可选的 `grader.t10_compiler_root`。只在有实际开发时间记录时传入 `--elapsed-seconds`。省略时报告用 `score_without_time` 给出扣分后的小计，时间分和榜单总分留空。

## 按原试验配置评分

保留原试验目录和配置，使用 [Runner 主机评分](../benchmark/runner/README.md#主机评分)入口。例如复核已交卷的 T08：

```bash
python3 evaluator/grade.py --config /data/trial/runner.yaml --task T08
```

Runner 检查配置和任务状态，按试验快照执行内置评测器或已配置的外部评分命令。结果位于试验目录的 `grading/T08/`。如需用新版验收器重评同一份 RTL，请使用上面的独立评分命令和新输出目录。

## 阅读结果

| 文件 | 用途 |
| --- | --- |
| `report.json` | 先看 `status`、`functional_total` 和分项得分。`delivery_attribution_pending` 表示交付问题还需归因 |
| `functional.json` | 按验收组查看通过数、总数和失败信息 |
| `functional_score.json` | 核对物理测量前的功能计分和资格 |
| `delivery.json`、`score_input.json` | 完整评分时核对交付复验结果和计分输入 |
| `evaluation.json` | 独立评分时核对验收器快照摘要、评测模式和计时来源 |

[计分规则](common/score_rules.json)定义分项和题目权重。[评分政策](../benchmark/scoring-policy.md)说明交付扣分、超时与有效种子的处理。[参考实现](reference/)按题号保存 RTL 和 `qualification.json`，正式物理数值统一取自 [PPA 基线](../benchmark/ppa-baselines.json)。

## 各题如何测量

[任务注册表](tasks/registry.py)将每道题绑定到功能检查和物理测量函数。[共享流程](common/grading.py)负责交付复验、源码一致性检查和计分。各题的独立功能入口为 `evaluator/tasks/Txx/check.py`。

| 任务 | 物理测量范围与专用检查 |
| --- | --- |
| T01–T07 | [整设计布局布线](physical/route.py)和[门级功耗](physical/power.py)。T01 使用[固定向量](tasks/T01/power_vectors.py)，T05 另做 [CDC 结构检查](tasks/T05/cdc.py) |
| T08 | [SRAM 映射](physical/T08/)后，重跑 111 次功能验收和 270 次并发压力测试，再测量含宏的完整 MAC |
| T09 | [CPU 验收](tasks/T09/)检查指令、总线、复位和周期行为。[cpu_workload](physical/grading.py) 校验固定 ELF，随后由通用流程布线整个 CPU、采集门级活动，按退休指令计能耗 |
| T10 | [阵列验收与测量](tasks/T10/README.md)检查严格数值、持续吞吐和 256 个 PE 的连接。面积和能耗覆盖全设计，时序取布线后的 PE 内部路径 |

## 扩展与验证

1. 在 [tasks/](tasks/) 中维护功能检查器、独立 oracle 和故障注入。检查器返回的分组 ID 应与[评分配置](common/score_rules.json)一致。用正确参考和可编译的错误变体验证每个新增检查。
2. 在 [registry.py](tasks/registry.py) 选择测量流程。整设计测量复用 [routed](physical/grading.py)，只需为特殊激励或映射提供准备函数。同步检查[公开工作区](../benchmark/runner/prepare_trial.py)的文件范围。
3. 在 [tests/](tests/) 增加回归。变更题面、分值或测量依赖后，核对[任务契约](../benchmark/tasks/)和参考资格。

```bash
python3 benchmark/tasks/validate_spec.py
python3 -m unittest discover -s evaluator
```

需要重新验证参考时，见 [T08 SRAM 资格流程](physical/T08/qualify.py)、[T09 参考资格](tasks/T09/freeze.py)和 [T10 变异测试](tasks/T10/README.md#变异测试)。
