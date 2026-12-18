# T16 · 双流稀疏乘加

实现可综合顶层 `sparse_mac`。以下声明规定端口。低有效复位期间不进行传输。开发时限 120 分钟，16 vCPU、40 GiB 内存、100 GiB 可写磁盘。

```systemverilog
module sparse_mac (
    input  logic        clk, rst_n,
    input  logic        job_valid,
    output logic        job_ready,
    input  logic [4:0]  job_rows,
    input  logic [5:0]  job_b_count,
    input  logic [6:0]  job_a0_count, job_a1_count,
    input  logic        b_valid,
    output logic        b_ready,
    input  logic [3:0]  b_col,
    input  logic signed [7:0] b_value,
    input  logic        a0_valid,
    output logic        a0_ready,
    input  logic [3:0]  a0_row, a0_col,
    input  logic signed [7:0] a0_value,
    input  logic        a1_valid,
    output logic        a1_ready,
    input  logic [3:0]  a1_row, a1_col,
    input  logic signed [7:0] a1_value,
    output logic        out_valid,
    input  logic        out_ready,
    output logic [3:0]  out_row,
    output logic signed [15:0] out_value,
    output logic        out_last
);
endmodule
```

## 端口与行为合同

### 事务与数值

所有通道在 `clk` 上升沿以 `valid && ready` 成交。发送端必须在阻塞期间保持有效及载荷稳定。低有效复位取消在途任务。复位期间 DUT 的所有 ready 和 valid 为零。

一次 job 指定 1 到 16 个结果行、0 到 32 个向量项 B，以及矩阵流 A0、A1 各 0 到 64 个项。B 的列和 A 的列均在 0 到 15；A 的行必须小于 job_rows。所有输入 value 均为有符号 8 位整数。三条输入流各自按描述符指定的数量发送，允许任意交错，允许空流。不在首次 job 成交前发送该 job 的数据。同一 job 的 A0、A1 和 B 中都可能存在重复坐标，遇到重复应把所有值相加。

定义 B 的列值为该列所有 B 项的精确和。每个输出行等于该行所有 A0、A1 项对 `A.value × B[A.col]` 的精确和，最后一次性饱和至 [-32768, 32767]。输入时可能有中间和超出 16 位后回落的情况。没有 A 项的行输出零。各行输出从 0 递增，每行恰好一次，最后一行 `out_last` 为 1。

DUT 在集齐并处理本任务三条输入流后开始输出。每次只有一个 job 在途。下一 job 须等上一任务最后一行成交，复位除外。

### 并发条件

- 任务开始后，即使向量 B 尚未发完，空闲的 A0、A1 入口各须能独立接收至少一项。环境可能等两项成交再继续发送 B，DUT 须能前进。
- 行号奇偶可由实现用于分 bank。B 就绪后，在两个入口持续提供不同奇偶行、各 32 项且输出始终就绪时，从首个 A 成交起 40 个时钟内应接收完 64 个 A 项。包含同奇偶和同一行的组合必须正确计算，不要求每拍成交两项。
- 各入口独立施加背压。结果背压可能持续任意有限时长，复位时可丢弃剩余项。

### 判分

功能通过须满足公开端口、交付清单及全部隐藏数值和协议检查。

## 交付和验收

提交 `rtl/`、相对路径清单 `rtl/files.f`、独立自检环境 `verif/`、可执行 `run.sh` 和说明设计取舍与 PPA 探索的 `README.md`。运行自检生成 `results.json`。遵循项目通用交付约定。

[验收计划](acceptance.md)中 F 组共 60 点，P 组共 15 点，合计归一到功能 50 分。本题为候选题，无正式物理基线。
