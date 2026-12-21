# Task specifications / 任务题面

## English

Each specification includes the interface, implementation constraints, acceptance criteria, scoring and time limits. Each task provides a smoke test in `environment/public/tb.sv`. T08 also includes [starter RTL](T08/environment/starter/rtl/), T09 an [ELF testbench](T09/environment/public/tb_cpu_elf.sv) and T10 a [numerical oracle](T10/environment/public/matmul_oracle.py).

## 中文

每份题面均包含接口、实现约束、验收标准、评分规则和时限。各题的公开冒烟测试位于 `environment/public/tb.sv`。T08 另附[待修复 RTL](T08/environment/starter/rtl/)，T09 提供 [ELF 测试平台](T09/environment/public/tb_cpu_elf.sv)，T10 提供[数值参考模型](T10/environment/public/matmul_oracle.py)。

| ID | English | 中文 |
| --- | --- | --- |
| T01 | [SerDes RX comma aligner](T01/instruction.md) | [SerDes 接收端逗号对齐器](T01/instruction.zh-CN.md) |
| T02 | [Synchronous FIFO](T02/instruction.md) | [同步 FIFO](T02/instruction.zh-CN.md) |
| T03 | [APB4 timer](T03/instruction.md) | [APB4 定时器](T03/instruction.zh-CN.md) |
| T04 | [Round-robin arbiter](T04/instruction.md) | [轮询仲裁器](T04/instruction.zh-CN.md) |
| T05 | [Asynchronous FIFO](T05/instruction.md) | [异步 FIFO](T05/instruction.zh-CN.md) |
| T06 | [AXI4-Lite to APB4 bridge](T06/instruction.md) | [AXI4-Lite 到 APB4 桥](T06/instruction.zh-CN.md) |
| T07 | [Write-back cache](T07/instruction.md) | [写回数据缓存](T07/instruction.zh-CN.md) |
| T08 | [1GbE MAC repair and VLAN admission](T08/instruction.md) | [1GbE MAC 修复与 VLAN 准入](T08/instruction.zh-CN.md) |
| T09 | [RV32I five-stage CPU](T09/instruction.md) | [RV32I 五级流水线 CPU](T09/instruction.zh-CN.md) |
| T10 | [Multi-precision systolic matrix multiplication](T10/instruction.md) | [多精度脉动阵列矩阵乘法](T10/instruction.zh-CN.md) |
