# 正式试验启动器

`benchmark.runner` 用一套固定状态机运行整套题目，把模型做题与主机评分拆成两条流水线：候选任务始终逐题串行，已经交卷的任务进入独立的单路评分队列。评分进程即使在全局物理实现锁上等待，也不会阻塞下一题启动。

## 设计边界

- 时间、CPU、内存、磁盘和 token 策略只读取 `benchmark/manifest.yaml`。本地配置不能增加 token、轮次、费用或模型响应时限。
- 每题使用新工作区、新 Agent home、新容器和新会话；只挂载本题工作区、公开 EDA 工具包和显式声明的工具路径。
- 仓库、验收器、参考 RTL、其他提交和历史会话不得挂入候选容器。
- 交卷后立即保存不可变 `submission/`；重启时已有 `agent_result.json` 的题目不会再次调用模型。
- 评分器只在主机运行，并通过全局文件锁保持物理流程单路串行。
- `grading/Txx/job_status.json` 明确区分等待全局锁、正在评分、失败与完成；长任务每分钟留下评分心跳。
- 单题评分失败会记录原因，后续交卷照常评分，队列排空后汇报错误。等待交付归因时保留测量证据，归因完成前该题不计入已评数量或总分。
- 配置、冻结输入或模型绑定发生变化时拒绝续跑，不自动“修补”证据。
- 认证值不写入 trial。Kimi 只把同一个可轮换 OAuth 目录直接挂入各题，避免多个凭证副本形成相互失效的刷新链。

CLI 专属的用户目录、启动参数、事件解析、模型/思考强度校验和认证处理都留在 `adapters.py`；任务编排、容器、计时、归档和评分队列不依赖具体模型。

用户或外部 Skill 当前一律拒绝挂载。官方内置 Skill 可在配置中明确启用。若今后需要比较外部 Skill，必须新增经过审查的只读挂载策略，不能复用宿主全局目录。

## 本地配置

在仓库根目录执行初始化。第一条命令生成默认的 Kimi 示例。第二条展示如何在同一个工作区添加一场独立的 Codex 试验。

```bash
python3 -m benchmark.runner init ../dicd-work
python3 -m benchmark.runner init ../dicd-work --adapter codex --name codex-01 --keep-private
```

`init` 只生成配置，不启动 CLI 或读取登录文件。省略 `--name` 时名称为 `runner`。已有同名配置或试验时，直接使用原配置续跑，或换一个名称。

- `config/<名称>.yaml` 记录路径和策略。核对 `agent.binary`、`profile`、`model`、`reasoning_effort` 和工具挂载。除 Kimi 示例外，需填写模型 ID。不要把凭证内容写进 YAML。
- `trials/<名称>/` 保存快照、答卷和评分记录。首次预检通过后配置与快照绑定。首次预检失败时可修正配置后重试。
- `locks/physical-grade.lock` 供同一工作区的试验共用。同一台机器上的多个工作区应将 `grader.lock` 指向同一文件。
- `private/<名称>/` 仅在使用 `--keep-private` 时保留各题的 CLI 私有文件，可用于复核原生会话记录。手写配置可指定 `private_root`。该目录可能含登录凭证，请勿分享。

默认复用本机 CLI 和指定的登录配置，每题仍使用独立的会话和用户目录。省略 `private_root` 时，运行期私有文件暂存在宿主机 `/tmp`，交卷后逐题清理，最后一题交卷后清理剩余状态。中断时会保留恢复所需的文件，系统清理临时目录后可能无法恢复。

可用 `--orfs-root` 或 `ORFS_ROOT` 指定 OpenROAD-flow-scripts。自动查找范围包括 `FLOW_HOME` 的上级目录、仓库同级目录和 `/opt`。若未找到，请填写 `orfs_root`。设置 `OSS_CAD_SUITE` 可添加该工具包的只读挂载。

| 适配器 | `binary` | `profile` / `options` |
|---|---|---|
| `kimi` | Kimi 可执行文件 | `profile` 指向 `.kimi-code`，并填写 `model_alias` |
| `codex` | Codex 可执行文件 | `profile` 指向 `.codex` |
| `claude` | Claude Code 可执行文件 | `profile` 指向宿主 `settings.json` |
| `zcode` | `zcode.cjs` | `options.provider_config` 指向用户管理的 provider JSON |
| `mcode` | 含 `configs/data-minimal.yaml` 的 Node 包内的 `cli.js` | `profile` 指向私有配置，`options.provider` 指定服务商 ID |
| `antigravity` | 固定版本的 `agy` | `profile` 指向仓库和 trial 之外的私有 OAuth 文件 |

默认使用英文题面 `instruction.md`（`task_language: en`）。`task_language: original` 选择中文题面 `instruction.zh-CN.md`。工作区只保留所选版本，统一命名为 `task.md`，其中包含本题验收与评分规则。
`agent.tools.web: false` 禁用 CLI 的网页搜索和抓取工具。该设置仍允许 CLI 直连模型服务，单独使用时不会限制 Bash 的网络访问。

Codex 可设置 `agent.options.network_access: false`，同时设置 `agent.tools.web: false`，
通过 CLI 的命令沙箱禁止工具进程创建网络连接；CLI 本身仍可连接模型服务。
该模式使用支持权限 profile 的 Codex CLI，文件访问继续由外层 Docker 挂载隔离。
Antigravity 的 `model` 使用包含思考强度后缀的完整 CLI 模型 ID。答题命令由 Antigravity 的终端沙箱执行，
宿主需支持其嵌套命名空间及 `linux-sandbox` AppArmor 配置。
`proxy_url: http://127.0.0.1:7897` 显式覆盖容器中大小写的 HTTP/HTTPS/ALL_PROXY，
避免继承宿主上另一套代理。容器使用 host 网络，因此该地址指向宿主的代理监听口。
Claude 的 `options.oauth_credentials` 可指向仓库和 trial 之外的专用 OAuth 凭证文件；
每题只复制该凭证到独立私有 home，交卷后将更新的凭证传给下一题，不挂载宿主插件、skills 或历史会话。
使用该选项时不要同时运行共用同一凭证链的其他 Claude 会话。

mcode 使用独立的私有数据目录，宿主机需安装 Node.js。配置文件放在仓库、试验目录和工具挂载路径之外。支持 `custom_provider.<provider>` 的 `anthropic-messages` 和 `openai-completions` 接口（`options.baseURL`、`options.apiKey`），或 `env` 中的 `ANTHROPIC_BASE_URL` 配合 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN`。可用 `agent.options.base_url` 核对服务地址。思考强度由 `--effort` 指定，Token 取 CLI 的原生统计，含缓存读写。

### 其他运行设置

通过 Claude Code 接入第三方 API 时，可在 `agent.options.provider_capabilities` 显式声明服务端的
`context_window`（输入与输出合计）和 `response_window`（单次输出），单位均为 token。
适配器据此设置 CLI 上下文、单次响应和自动压缩窗口，不继承宿主配置中的输出限制。
这些值必须对应已确认的服务端能力并保存在试验配置中，不是整题 token 预算；总用量仍只记录、不截停。
提供商自行生成思考时使用 `reasoning_effort: auto`，不发送 Anthropic 专属的 effort 或扩展思考预算。
API 认证 profile 应独立于 OAuth profile；协议转换服务使用独立实例和端口，不切换另一场试验的全局配置。

初始化会把配置指定的仓库文件复制到 trial 的 `frozen/ic_bcmk/`，并在
`snapshot_inventory.json` 中逐文件记录哈希。`run_manifest.json` 的 `frozen_sha256`
标识这份初始文件快照；`source_commit` 仅记录来源仓库的 Git 基线，
`source_worktree_dirty: true` 表示快照还包含未提交改动，不能把它当成纯提交版本。
不同模型可以使用相同快照，但各自的题目工作区、私有 CLI home、会话和交付 RTL 独立。
模型容器只接收准备后的公共材料，不挂载私有评估器。trial 外层的额外监控、续跑或
评估修复脚本不自动属于初始快照，使用时应另存来源及哈希。

### 主机评分

默认由试验快照中的 [evaluator/grade.py](../../evaluator/grade.py) 评阅 T01–T10。配置 `orfs_root` 和全机共享的 `grader.lock` 即可。T10 门级功耗编译默认使用主机 PATH 中的 Verilator，可用 `grader.t10_compiler_root` 指定包含 `bin/verilator` 的安装目录。候选的 `run.sh` 在独立断网容器中复验。

使用当前验收器评阅任意答卷或重评历史答卷，见[独立评分](../../evaluator/README.md#独立评分)。要按原试验的冻结规则评分，使用下列命令。它复用同一把锁及已有有效报告，不启动模型。

```bash
python3 evaluator/grade.py --config ../dicd-work/config/runner.yaml --task T08
```

如需接入外部评分器，设置 `grader.command` 参数列表，其中必须包含 `{task_id}`，并写入 `{grading}/report.json`。可用占位符为：`{task_id}`、`{trial_root}`、`{task_root}`、`{submission}`、`{grading}`、`{repo_root}`、`{frozen_repo}` 和 `{elapsed_seconds}`。认证、模型调用与评分命令互不共享目录。

T10 的分组评分可通过 `evaluator/common/scoring.py score_input.json --t10-functional-report functional.json`
或 `build_t10_score_input()` 绑定独立验收证据。该入口分别判断持续流安全门槛和其他组的数值通过情况，
保留通过的 MM-SYSTOLIC 分数；完整数值验收仍是 PPA 与时间分的前提。

共享主机可显式设置 `grader.cpu_weight`（1–10000），由评分启动器在独立的 systemd 用户 scope
中执行评分，并记录实际 cgroup、CPU 时间、节流和压力信息到外部评分目录的 `resource_usage.json`。
权重只影响调度优先级，不增加线程、模型资源或评估时限，也不代表独占 CPU。配置后若不能应用该权重，
评分会报基础设施错误，不静默退回普通优先级。复核墙钟超时前，应检查资源竞争；恢复测量使用新目录并保留旧现场。

先进行预检（生成快照和运行清单，不调用模型）：

```bash
python3 -m benchmark.runner ../dicd-work/config/runner.yaml --preflight-only
```

确认生成的 `run_manifest.json` 后启动：

```bash
tmux new-session -s ic-bcmk-run \
  "python3 -m benchmark.runner ../dicd-work/config/runner.yaml"
```

向 trial 根目录写入 `STOP` 只会阻止下一道题启动，不会抹除正在运行或已经交卷的现场。

## 必须保持的回归性质

测试覆盖以下不变量：

- 上一题评分被阻塞时，下一题仍然启动；
- 单题评分失败或等待交付归因时，后续评分继续；重启只重试可重试的任务；
- 评分器自身永远只有一个并发实例；
- 未显式声明 Skill/联网/多 Agent 政策时拒绝配置；
- 任意隐藏 token、轮次或费用限制均被拒绝；
- 容器使用清单中的资源，允许交换空间，不增加 PID 上限；
- 私有评分目录不能挂进候选容器；
- Kimi OAuth 直接共用一条可轮换认证链，密钥不复制进 trial；
- 配置或冻结输入变化后不能冒充原试验续跑。

最终评分报告需包含与目录一致的 `task_id`、`status`（`scored` 或 `scored_candidate_failure`）和数值 `display_score`。交付待归因使用 `delivery_attribution_pending`，不计入总分。

在仓库根目录运行回归。

```bash
python3 -m unittest discover -s benchmark/tests -p 'test_runner_*.py'
```

## Harbor

[快速开始](../../README.zh-CN.md#4-运行-harbor-训练任务)使用 Harbor 0.30.0 和[共享镜像](../../env/harbor/README.md)。将任一完整的 `Txx/` 目录交给 `harbor run -p` 即可。无需本地 runner 配置、宿主机验收插件或仓库挂载。

- **答题**　默认使用 `instruction.md`。如需中文，在任务副本中用 `instruction.zh-CN.md` 替换它。Harbor 仅将 `environment/` 放入断网的答题工作区。用 `-a oracle` 运行 `solution/solve.sh`，用 `-a nop` 验证空交付。训练可用 `-a module:Class -m MODEL` 接入宿主机推理，模型仅通过 Harbor 接口操作工作区。
- **验收**　Harbor 收取白名单交付件，在新的断网容器里执行 `tests/test.sh`。自测以普通用户重放，隐藏验收使用原始公开材料和 `tests/trusted/`。三种子 ASAP7 测量与 T10 v16 规则沿用 V1。验收上限为 12 小时。
- **计时**　从答题环境通过就绪检查到收卷开始，包含这段时间内的 Agent 初始化和文件传输，不含验收时间。计分用时封顶为该题时限。与 V1 runner 的精确起跑计时比较时应注明这一差异。
- **结果**　每个 trial 的 `artifacts/dicd-answer/` 保存答卷，`verifier/report.json` 保存功能、PPA、用时和交付扣分。读取 `result.json` 中的 `verifier_result.rewards.reward`，取值为最终分除以 125。工具异常、收卷不完整或交付责任待定时没有最终奖励，训练应排除这些样本。

维护验收逻辑时修改仓库级源码，再用 `python3 -m benchmark.runner.harbor_task --write` 同步任务包。省略 `--write` 可检查一致性。
