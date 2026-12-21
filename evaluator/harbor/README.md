# T11–T20 · Harbor 风格 SKY130HD 评测

每个任务的 `instruction.md` 是模型提示，`environment/` 是作答输入，`solution/` 是黄金实现，`tests/` 是独立评分端。每题的 tests/trusted 自带编译、单时钟结构核对、形式化、映射和 STA 脚本。复制单个任务时无需复制本仓库其他目录。该目录是可在本机运行的参考评测，未加入 v0.3 的正式 manifest。

十题的唯一入口是仓库根目录 [tasks/](../../tasks/)，提交清单为 `rtl/filelist.f`。T11–T20 仅作导出别名。原有 ASAP7 评测和榜单保持独立。

|题目|设计|仿真场景|有界步数|
|---|---|---:|---:|
|[T11](../../tasks/dma-2d)|双队列二维 DMA|52|18|
|[T12](../../tasks/burst-width-bridge)|突发位宽转换|20|16|
|[T13](../../tasks/multicast-switch)|多播交换机|20|10|
|[T14](../../tasks/ecc-scrub-store)|ECC 巡检存储|20|16|
|[T15](../../tasks/lz-stream-decoder)|流式字典解压|35|18|
|[T16](../../tasks/sparse-mac)|稀疏乘加|11|24，未覆盖时重查至 144|
|[T17](../../tasks/rate-fir)|可变采样率 FIR|10|12|
|[T18](../../tasks/canonical-decoder)|动态规范 Huffman 解码|24|84|
|[T19](../../tasks/packet-reassembly)|分片重组与 CRC|20|10|
|[T20](../../tasks/transactional-store)|嵌套事务存储|20|14|

## 如何使用任务目录

从仓库根目录执行以下命令，按[上游数字题模板](https://github.com/Peiki0622/chip_rtl_harbor/tree/b31c592e7955356d59a1f2ff343e959a2bbf1eed)使用 tasks 下的设计名作为 task_id，原 T11–T20 仅用于本地索引。每题根目录只有五项，部署时须将模型和评分端分开。

```text
tasks/dma-2d/
├── task.toml
├── instruction.md
├── environment/
│   ├── ndf.yaml, ndf.lock
│   ├── public/    interface.sv, interface.json
│   ├── spec/      intent.md, timing.md, functions.md, constraints.md
│   └── rtl/       filelist.f
├── solution/      solve.sh, rtl/
└── tests/
    ├── test.sh, Makefile
    └── trusted/   interface_ref.sv, interface_ref.json, common/,
                  env/, check/, sim_verilator/, sim_xz/, cdc/, formal/, ppa/, score/
```

验证上游格式时，把 HARBOR_TEMPLATE 指向上述仓库的本地检出。运行以下命令前需配置下面的评测工具。第二条会运行十个空提交和十个黄金提交。

```sh
python3.12 "$HARBOR_TEMPLATE/scripts/validate_tasks.py" --tasks-dir "$PWD/tasks"
python3.12 "$HARBOR_TEMPLATE/scripts/validate_tasks.py" --tasks-dir "$PWD/tasks" --run-verifier
```

## 只向模型提供一题

在仓库根目录执行。将 OUT 设为仓库之外的独立实验目录。导出目标必须尚不存在。只读核对包内容时只需 Python 3.12 和 PyYAML，单题导出只使用标准库。

```sh
export OUT="$(mktemp -d "${HOME}/rtl-pilot-XXXXXX")"
python3.12 -B evaluator/harbor/check.py --out "$OUT"
python3.12 -B evaluator/harbor/workspace.py T11 "$OUT/work"
```

将 **仅这个 work 目录** 复制到干净的离线作答容器 `/work`。给模型读取 `/work/instruction.md`。不要挂载仓库、父目录、Git 历史、实验目录、凭据、验证器或历史缓存。每个模型使用新副本，只回收 `/work/rtl`。文件导出本身不隔离进程。能浏览公网或宿主文件系统的模型仍可能找到公开答案，公开发布无法排除训练集污染。

`workspace.py` 按固定路径和 [已审核内容哈希](public-sha256.json) 导出，拒绝链接和额外文件。变更题面后应复查输入再更新哈希。`check.py` 测试额外答案文件、指向答案的链接以及被覆盖的规格文件。它不注册新题到正式调度器。

## 评测机

需要 Linux x86-64、GNU Make、Python 3.12、PyYAML、可用的 bubblewrap 与用户命名空间、系统 C++17 编译器和支持 C++20 的 g++。实测使用 GCC Toolset 14，代码检测其标准安装位置，缺失时使用系统工具链。设置下列绝对路径，使用前确认文件来自可信来源。

|变量|内容|
|---|---|
|VERILATOR_HOME|Verilator 5.052 安装前缀，包含 bin/verilator 和 share/verilator|
|SKY_TOOLS|其下放置 oss-cad-suite 和 opensta-native/sta。前者含 Icarus Verilog、Yosys 0.69+150、Slang、yosys-smtbmc、Bitwuzla，后者为 OpenSTA 3.1.0|
|SKY_MAP|Yosys 0.50 安装前缀，含 bin/yosys 与 bin/yosys-abc|
|SKY_LIB|[ORFS sky130hd](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/master/flow/platforms/sky130hd/lib) 的 sky130_fd_sc_hd__tt_025C_1v80.lib，SHA-256 为 ec0e1067a35c8bf20b11e58d1e8ac53326067e4dac84a125cc1b917a3518d0d9|
|SKY_RUNS|仓库和作答工作区之外的独立、可写实验目录|

不提供工艺库、工具二进制或预构建镜像。各题 task.toml 的镜像名是本地部署标签。使用同一基础镜像启动两个隔离实例。作答端 healthcheck 要求非 root 用户、可写的 rtl 目录、完整的输入，以及不可见的评分目录、解答目录与 Docker socket。该检查不能替代断网和文件系统隔离。作答实例须仅将本题 environment 的内容复制到 /work，另传 instruction.md。评分实例应安装上述依赖，挂载本题 tests 到 /tests、回收的 RTL 到 /work/rtl，允许嵌套 bubblewrap。禁止将解答和评测工具装入作答镜像。下列验证走本机入口，未验证 Harbor 容器调度。

## 独立复测

```sh
export SKY_RUNS="$OUT/runs"
# 在新目录验证全部黄金解，调用 solve.sh、test.sh、Makefile 并对照冻结回执
python3.12 -B evaluator/harbor/check.py --out "$OUT" --replay --jobs 2
# 每题翻转一个输出位，要求生成断言反例
python3.12 -B evaluator/harbor/check_formal.py
# 模型交卷后只运行评分入口
WORK_DIR="$OUT/work" VERIFIER_LOGS_DIR="$OUT/logs" tasks/dma-2d/tests/test.sh
```

每次评分创建单独目录，首行给出路径。查看 grade.json、simulation.log、formal/ 和 ppa/。VERIFIER_LOGS_DIR 下生成 grade_report.json、reward.json 和 reward.txt，奖励为总分除以 100。请以进程成功退出和当次新回执为准，基础设施错误需复核。工具或评分代码变动会使指纹不符。如需建立另一组本地基准，在独立副本中执行 `python3.12 -IB tasks/dma-2d/tests/trusted/score/aggregate_score.py --gold`。该操作会覆盖对应的 tests/trusted/ppa/reference.json，不要与原基准混排。

八个阶段与上游 AXI4 数字题的目录及脚本名一致，Makefile 通过 score/aggregate_score.py 串联，阶段结果写入 stage_reports/。sim_xz 使用 Icarus 检查复位释放后两个周期的有效信号，原生编译不支持时使用 Slang 和 Yosys 降级到 Verilog 后复测，标记为 pass_lowered。此项仅供诊断，不参与计分。十题均为单时钟同步设计，单时钟结构不合格整题得零分。cdc/run_cdc.py 在扁平化网表检查寄存器和存储器时钟引脚、极性及锁存器，不提供异步 CDC 证明。F01 的仿真得 45 × r，r 为通过场景比例，T14 与 T15 整组计分。T01 的独立断言无反例且取得背压后的传输见证再得 15 × r。各题 tests/trusted/formal/formal.sv 与 formal.json 给出输入族和窗口。有界结果不证明全部输入和任意长度下的正确性。覆盖未达与安全反例分别记录。

全部通过才测 PPA。TT 1.8 V 25 °C，12 ns 时钟，输入输出各 1 ns，输入转换 0.1 ns，负载 10 fF，setup 不确定度 0.2 ns。映射后对非时钟高扇出网加 12 路缓冲树。面积、工作负载时间、估算功耗权重为 15、15、10。时间为负载周期数乘以约束周期减 setup WNS 后的周期。默认使用 Harbor 系数 0.30，每项得分为权重乘 min(1, 0.30 × 参考值 / 实测值)。setup 违例时 PPA 为零。黄金自比 72 分，满分 100 分。仅复核旧版计分时，可在单次 test.sh 调用前设置 SKY_PROFILE=sky90 采用 0.75 系数，黄金自比 90 分。新旧分数不得直接混排。采用固定活动率估算功耗，未包含布线寄生或物理签核。

黄金来源为本项目的二维 DMA 和多播结构优化，以及先前独立 28 nm 试验中 GPT-6.2 生成的其余八个设计。全部在 SKY130HD 下重测。参考实现用于校准 PPA，功能和形式化检查直接依据协议，不加载黄金 RTL 作判分依据。
