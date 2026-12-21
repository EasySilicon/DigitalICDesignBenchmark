# T10 评测指南

本页面向评测者，命令均从仓库根目录运行。接口、编码、验收组和分值见[中文题面](../../../benchmark/tasks/T10/instruction.zh-CN.md#验收与评分规则)和[英文题面](../../../benchmark/tasks/T10/instruction.md#acceptance-and-scoring)。[v16 参考实现](../../reference/T10/README.md)使用 V1 严格精度 `exact-dot-v1`。

## 独立验收

按[统一入口](../../README.md#独立评分)评阅新答卷或历史 RTL。先检查功能，确认具备 PPA 资格后再用完整评分命令。两次运行各用独立的输出目录。

```bash
python3 evaluator/grade.py --task T10 --submission /data/answer \
  --functional-only --output /scratch/t10-functional
```

主流式功能仿真使用 Linux `prlimit`（util-linux）限制仿真进程的 CPU 时间，预算为 1,200 秒。各线程的用户态和内核态 CPU 时间累加，等待调度的时间不计入。超限时中止本次验收，不用未完成的输出计分。编译、独立复位检查和 PPA 的时限另计。

`functional.json` 中的 `groups` 给出九组计数，`structure` 记录网表检查结果，`reset_probe_passed` 记录独立复位检查，`stream_line` 记录各阶段的输入气泡及完成块数。定位错误可先看 `failures` 和 `log_tail`。完整功能资格还要求全部数值、协议和持续吞吐检查通过。

只调试流式检查器时，可直接运行 [check.py](check.py)。JSON 报告写到标准输出，`--output-dir` 保存向量摘要等产物。下例使用与[任务注册表](../registry.py)一致的功能种子。

```bash
out=$(mktemp -d)
python3 evaluator/tasks/T10/check.py /data/answer --seed 20260925 \
  --output-dir "$out/artifacts" > "$out/functional.json"
```

### 测试覆盖

[流式测试平台](../../hidden/T10/tb_hidden_T10_stream.sv)从固定端口驱动完整阵列，逐块检查 16 行、256 个输出点。正式流共 2,898 块，计算 741,888 个输出点。下表按激励阶段统计，计分时按题面的验收组归类。

| 激励阶段 | 块数 | 检查重点 |
| --- | ---: | --- |
| 数值、协议与边界向量 | 1,106 | 十种格式、极值、抵消、舍入和特殊值。MX 覆盖独立行列尺度、k=31/32 分界及中间溢出后抵消 |
| 同格式连续流 | 1,024 | 两种 4 位格式各 256 块，其他八种格式各 64 块。核对首拍间隔、稳态行槽占用和首末行延时 |
| 混合格式连续流 | 512 | 强制 4→16 和 16→4 切换，在途块的模式、尺度和输出 ID 必须保持对应 |
| 背压与恢复 | 256 | 128 块 INT8/MXFP4 混合流和 128 块 MXFP4 满速流。连续停顿 32 拍时核对行槽稳定、块内握手和恢复后的行序 |

[向量生成器](vectors.py)和[范围补充用例](range_cases.py)构造输入。[快速 oracle](fast_oracle.py)用精确二进制运算核对结果，[公开 oracle](../../../benchmark/tasks/T10/environment/public/matmul_oracle.py)供交叉验证。[复位探针](../../hidden/T10/tb_hidden_T10_reset.sv)检查运行中复位清除在途块，复位释放后不得出现旧块的结果。

[结构检查器](structure.py)在 Yosys 展开的网表上检查 256 个 PE、横纵两组逐跳寄存链、局部累加反馈、操作数与结果的连通性，以及 PE 外状态位上限。[计分证据检查](score_evidence.py)单独判定 `MM-SYSTOLIC`，其他数值组出错时仍可保留已满足的吞吐和结构项。进入 PPA 仍须功能满分。

## 变异测试

[故障注入程序](mutation.py)校验[参考源码哈希](../../reference/T10/qualification.json)，在临时副本的顶层或 PE 中一次改动一处。14 个故障覆盖握手、四行输出、块与行标记、操作数和尺度传递、数值编码、复位与首拍元数据。

```bash
python3 evaluator/tasks/T10/mutation.py --work-root /scratch/t10-mutations --focused
```

指定仓库外的新目录。`--focused` 选取 108 块，省略时运行全部 2,898 块。`--only` 可指定单个故障，`--jobs` 控制并发。正确参考和复位变异体另跑复位探针。正确参考须通过全部所选检查，变异体须触发对应的数值错误、协议违例或复位断言。编译失败、工具异常和无关的结构失败均不计为检出。

## v16 物理测量

完整评分使用 [grade.py](../../grade.py) 的 `--submission` 模式，不加 `--functional-only`。工具环境可通过 `--environment` 指定，另可用 `--t10-compiler-root` 选择包含 `bin/verilator` 的工具目录。

- **面积**包含 256 个 PE 和实际映射的外围逻辑。
- **能耗**由完整门级 DUT 运行 200 块固定激励，检查数值与协议后采集活动。按实例平均的 PE 功耗乘 256，再加入外围功耗和顶层输入负载充电，避免重复计入边界负载。外围采用零线长和理想顶层时钟的布局前估算。
- **时序**取单 PE 布线后提取的内部寄存器路径。跨 PE、外围路径和完整阵列时钟树不在时序测量范围内。

具体口径见 [PPA 契约](../../../benchmark/tasks/T10/environment/ppa.md)。[基线](../../../benchmark/ppa-baselines.json)中的 `tasks.T10` 是正式参考值。[共享评分器](../../common/scoring.py)核验测量范围及逐种子成本。历史单 PE 面积和能耗不能直接套用 v16 基线。

### 使用已完成的 PE 物理结果

批量重评已有物理检查点时，使用 [measure.py](../../physical/T10/measure.py) 和仓库外的任务配置。

```bash
python3 evaluator/physical/T10/measure.py --campaign /data/campaign.json
```

配置包含 `output`、`grade_lock`、`orfs`、`jobs` 和可选的 `compiler_root`。每个任务提供唯一的 `label`、`model_dir`、`source_sha256` 和 `functional_report`。文件记录包含 `path`、`bytes`、`sha256`。模型目录保存原答卷和三个种子的物理输入与完成记录。

- 省略 `shell` 时自动综合外围。复用外围网表时同时提供 `shell` 和 `shell_proof`，评测器核对候选源码及映射网表身份。
- `power_records` 按种子指定已有功耗记录，`peripheral_cache` 提供可复核的外围活动结果。复用前检查网表、物理检查点、活动窗口和相关证据。
- 未指定 `reference_measurement` 或 `reference_label` 时使用正式基线。自选参考须满足同口径的三种子资格。

[调度器](../../physical/T10/scheduler.py)为每份答卷启动独立的 40 GiB 进程组，测量时持有共享 EDA 锁。使用相同配置和输出目录重启控制器可接回仍在运行的进程。单份失败后队列继续。查看 `progress.json` 定位失败项，查看 `scores.json` 核对已计分项目。`queue_finished` 表示队列处理结束，`all_scored` 表示每份答卷均已计分。

默认八小时的工作进程时限用于回收异常现场，触发后标记为基础设施未完成。每种子的物理实现和功耗编译另按[评分政策](../../../benchmark/scoring-policy.md)计时。已有 PE 全局布线检查点时，[恢复函数](../../physical/T10/resume.py)校验源码、种子、工具与检查点，在新目录继续详细布线并保留累计耗时。

## 回归测试

```bash
python3 -m unittest evaluator.tests.test_runner_t10_generation \
  evaluator.tests.test_t10_structure_check evaluator.tests.test_ppa_power_t10 \
  evaluator.tests.test_t10_hybrid_ppa evaluator.tests.test_t10_hybrid_scheduler
```
