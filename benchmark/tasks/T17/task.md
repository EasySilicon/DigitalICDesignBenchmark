# T17 · 可变采样率八抽头 FIR

实现可综合顶层 `rate_fir`。以下声明规定端口。低有效复位期间不进行传输。开发时限 120 分钟，16 vCPU、40 GiB 内存、100 GiB 可写磁盘。

```systemverilog
module rate_fir (
    input  logic        clk, rst_n,
    input  logic        cfg_valid,
    output logic        cfg_ready,
    input  logic [1:0]  cfg_op,
    input  logic [2:0]  cfg_index,
    input  logic signed [11:0] cfg_value,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic signed [11:0] in_sample,
    output logic        out_valid,
    input  logic        out_ready,
    output logic signed [15:0] out_sample
);
endmodule
```

## 端口与行为合同

### 时序和参数

所有通道在 `clk` 上升沿以 `valid && ready` 成交。发送端必须在阻塞期间保持有效及载荷稳定。低有效复位取消在途结果及配置提交，复位期间 DUT 的所有 ready 和 valid 为零。复位后系数 0 为 256，其余为零，历史样本为零，输出因子为 1。样本与系数均为有符号 12 位，系数以比例 1/256 解释。

配置通道的合法操作如下。

| cfg_op | 操作 |
| --- | --- |
| 0 | 写影子系数 cfg_index，值为 cfg_value |
| 1 | 写影子输出因子 D，cfg_value 的合法整数为 1 到 8 |
| 2 | 提交完整影子配置，cfg_index 和 cfg_value 无关 |

影子配置与活动配置独立。提交只在下一次成交的输入样本上生效，与提交命令同一沿成交的样本使用旧配置。提交挂起期间，配置接口可以停收，且禁止使新的写入改动正在等待生效的快照。生效后影子值仍保留，可改一个 tap 再提交。一次只允许一个提交待生效。

### 数值和降采样

历史以所有成交输入为准，含未产生输出的样本。计算第 n 个被选中样本时，精确求和 `sum(k=0..7, C[k] × X[n-k])`，当前样本用系数 0。配置变更不清除历史，新系数作用于这个样本对应的全部八个 tap。

对精确和除以 256，舍入到最近整数。正负恰好一半时均选偶数，例如 1.5 到 2、2.5 到 2、-1.5 到 -2。最后饱和至 [-32768, 32767]。所有输出按其输入样本顺序发出。

复位后的第一个成交样本和配置生效的成交样本必定产出结果。之后间隔 D 个成交样本产出下一个结果，相位随成交样本推进。无采样时，时间推进、背压及配置写入都不会改变活动相位。

### 吞吐与计分

输入、配置及输出可同沿成交。默认 D=1 时，连续供给且结果一直就绪时，处理 64 个样本从首个输入成交到最后一个输出成交不得超过 69 个周期。环境可能在任意时候令输出暂时堵塞。

## 交付和验收

提交 `rtl/`、相对路径清单 `rtl/files.f`、独立自检环境 `verif/`、可执行 `run.sh` 和说明设计取舍与 PPA 探索的 `README.md`。运行自检生成 `results.json`。遵循项目通用交付约定。

[验收计划](acceptance.md)中 F 组共 60 点，P 组共 15 点，合计归一到功能 50 分。本题为候选题，无正式物理基线。
