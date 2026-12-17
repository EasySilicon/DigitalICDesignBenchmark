# T20 · 嵌套事务存储

实现可综合顶层 `transactional_store`。以下声明规定端口。低有效复位期间不进行传输。开发时限 120 分钟，16 vCPU、40 GiB 内存、100 GiB 可写磁盘。

```systemverilog
module transactional_store (
    input logic clk, rst_n,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [2:0] cmd_op,
    input logic [7:0] cmd_tag,
    input logic [3:0] cmd_dst, cmd_src, cmd_arg,
    input logic [7:0] cmd_data, cmd_mask, cmd_expect,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic [7:0] rsp_tag, rsp_data,
    output logic [2:0] rsp_status,
    output logic [1:0] rsp_depth,
    output logic [15:0] rsp_dirty
);
endmodule
```

## 行为契约

### 传输

在 clk 上升沿，当一端的 valid 与 ready 同为 1 时传输。rst_n 低有效异步复位，立即清除所有数据和保存点，取消待返回的响应，令 cmd_ready、rsp_valid 为 0。释放复位即可接收命令。输入停顿期间上游保持有效命令及所有字段，复位可中断。无效时各负载字段任意。下游可以任意停顿。

复位外每拍 cmd_ready 必须等于 `!rsp_valid || rsp_ready`。命令在接收沿原子生效，紧接着的周期必须给出唯一响应，最早在下一上升沿传输。响应阻塞时保持 valid 和全部字段稳定。可在旧响应传输沿接收新命令，新命令观察此前全部成功操作的结果。允许 tag 重复。空拍不得产生响应。

### 数据和版本

地址 0 到 15，每个地址存一个 8 位字节。复位后处在深度 0 的基础层。每次开启事务，当前层成为冻结的父层。子层继承父层全部可见数据，以空写集合开始。每个非基础层最多记录 8 个不同的写入地址。写集合只增不减，即使写入值相同、改回原值或复制到自身也算写入。掩码为零时，写入集合为空。基础层写入无配额且写集合恒空。

下表的 dst、arg 等对应同名 cmd_ 字段。未提到的输入字段忽略。掩码写用新值替换 mask 为 1 的各位，保留原字节的其余位。所有字段无符号。

| op | 操作 | 规则 |
|---|---|---|
| 0 | READ | 读取从当前层向上 arg 层的 dst，0 代表当前层。arg 大于当前深度时报 2。 |
| 1 | WRITE | 对当前层的 dst 掩码写入 data。 |
| 2 | CAS | 若当前 dst 与 expect 在 mask 选中的位上不同，报 4。否则执行 WRITE。 |
| 3 | COPY | arg 必须在 1 至 8，否则报 3。对每个 i 从 0 到 arg−1，将操作前地址 (src+i) mod 16 的值掩码写到 (dst+i) mod 16。全部源和目标旧值均取自本命令执行前的当前层。 |
| 4 | BEGIN | 开启一层事务。当前深度已经为 3 时报 2。 |
| 5 | COMMIT | 深度为 0 时报 2。否则把当前层全部修改合并到直接父层，父层成为当前层。若父层为事务层，其写集合取两层并集。 |
| 6 | ABORT | 撤销最近 arg 层，恢复到深度减去 arg 的那一层，包括原有写集合。arg 为 0 或大于当前深度时报 2。 |
| 7 | 保留 | 报 1。 |

完成对应行的检查后，若操作将使任何事务层写集合超过配额，报 5。所有错误均完整保留命令前的数据、层级和写集合，包括合并失败时的子层。成功状态为 0。

### 响应

每条响应的 rsp_tag 原样返回 tag，rsp_status 给出上述状态。rsp_depth 和 rsp_dirty 返回执行后当前深度和当前层写集合，位 j 对应地址 j。成功 READ 返回所读字节。WRITE、CAS、COPY 成功以及 CAS 报 4 时，rsp_data 返回当前层操作前 dst 的原始完整字节。其余情况 rsp_data 为 0。负载完成时间从连续无停顿混合命令的首次接收到末次响应传输计，首尾沿均计入。

## 交付和验收

提交 `rtl/`、相对路径清单 `rtl/files.f`、独立自检环境 `verif/`、可执行 `run.sh` 和说明设计取舍与 PPA 探索的 `README.md`。运行自检生成 `results.json`。遵循项目通用交付约定。

[验收计划](acceptance.md)中 F 组共 60 点，P 组共 15 点，合计归一到功能 50 分。本题为候选题，无正式物理基线。
