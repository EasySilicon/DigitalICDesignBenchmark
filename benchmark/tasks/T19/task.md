# T19 · 乱序分片重组与 CRC

实现可综合顶层 `packet_reassembly`。以下声明规定端口。低有效复位期间不进行传输。开发时限 240 分钟，16 vCPU、40 GiB 内存、100 GiB 可写磁盘。

```systemverilog
module packet_reassembly (
    input logic clk, rst_n, tick,
    input logic s_valid,
    output logic s_ready,
    input logic [1:0] s_id,
    input logic [3:0] s_tag,
    input logic s_open,
    input logic [7:0] s_seq,
    input logic [31:0] s_data,
    input logic [3:0] s_keep,
    input logic s_end,
    output logic m_valid,
    input logic m_ready,
    output logic [1:0] m_id,
    output logic [3:0] m_tag,
    output logic [1:0] m_status,
    output logic [15:0] m_data,
    output logic [1:0] m_keep,
    output logic m_last,
    output logic [7:0] m_crc
);
endmodule
```

## 重组协议

### 端口与生命周期

单时钟上升沿采样，valid 和 ready 同为 1 时成交，阻塞期间发送者保持 valid 和载荷。异步低有效复位取消全部事务，复位期间 s_ready=m_valid=0，释放后四个 ID 均空闲，轮询从 0 开始。所有量无符号。下文的拍初状态均指当前采样边沿前的状态。

每个 s_id 独立从空闲进入收集中，再进入封存（等待输出或正在输出），最后回到空闲。每拍可以同时接收一条输入命令、输出一拍并采样独立的 tick。

- s_open=1 为建包，仅在指定 ID 空闲时 s_ready=1。采样 s_tag 和基序号 s_seq，忽略其他载荷。长度未知，尚无字节，计时器清零。即使末拍输出同时成交也要等下一拍才能重用 ID。
- s_open=0 为分片，s_ready 恒为 1。仅当指定 ID 处于收集中且 tag 相同才处理，否则静默丢弃，包括错代、空闲和已封存的分片。tag 可重用，环境保证同一 ID 和 tag 不会冒充另一个同名实例。
- s_ready 对应当前 s_id 和 s_open，即使 s_valid=0 也要符合上述规则。

### 分片与封存

报文长 1..16 字节。第 i 路（i=0..3）仅在 s_keep[i]=1 时有效，其字节为 s_data[8*i+:8]，逻辑位置为 (s_seq + i − 基序号) mod 256。只检查有效路，允许稀疏掩码、跨 255 回绕、同值重传和部分重叠。

s_end=1 声明整个报文的长度为本片最高有效路的逻辑位置加 1。可在最初的分片声明，可多次声明相同长度。即使已经连续收齐 16 字节也必须等到声明。对一条匹配的分片，依以下优先级处理。

1. 掩码全零、任一有效位置大于 15、声明长度与已知长度不同、已收到或本次收到的位置超出已声明或本次声明的长度时，封存为格式错（状态 1）。
2. 任一位置与已收同位置字节不同则封存为冲突（状态 2）。
3. 合并字节和长度声明。长度已知且从位置 0 至长度减 1 全部有效，立即封存为成功（状态 0）。
4. 其余情形继续收集或按下节超时。错误报文不输出数据前缀。

### 超时

对拍初正在收集的每个 ID，如果本拍首次获得长度或至少增加一个有效位置，计时器归零，优先于 tick。否则每个 tick=1 的边沿累计一次，第 8 次封存为超时（状态 3）。未匹配、上游阻塞、纯重复分片均不刷新。tick 可连续为 1。成功、格式错或冲突优先于超时。建包当拍不计时。

### 包级轮询与输出

m_valid 必须等于拍初存在封存 ID。若未锁定输出，从轮询起点沿 0→1→2→3→0 循环选择第一个封存 ID。本拍新封存的 ID 从下一拍起参与。首拍一经呈现，直至该包末拍成交始终锁定该 ID，即使首拍连续阻塞也不允许改选。末拍成交时释放该 ID 并将轮询起点设为其后一位。相邻包间只要有封存 ID 就不能插入空拍。

每拍输出 m_id、建包时的 m_tag 和 m_status。错误包仅输出一拍，m_last=1，m_keep、m_data、m_crc 都为 0。成功包按位置从 0 起每拍两个字节，先发的在低 8 位。m_keep=3，只有奇数长度末拍 m_keep=1 且高字节清零。仅最后一拍 m_last=1。

m_crc 为本包从首字节至当前拍所有有效字节（含本拍）的 CRC-8。初值 0，无反射，无最终异或。每个字节先与寄存器异或，再执行 8 次左移，每次取移位前最高位，若为 1 则移位后再异或 0x07，每步只保留低 8 位。按低字节、高字节顺序，仅成交才推进，单字节 0x01 对应 CRC 0x07。

## 交付和验收

提交 `rtl/`、相对路径清单 `rtl/files.f`、独立自检环境 `verif/`、可执行 `run.sh` 和说明设计取舍与 PPA 探索的 `README.md`。运行自检生成 `results.json`。遵循项目通用交付约定。

[验收计划](acceptance.md)中 F 组共 60 点，P 组共 15 点，合计归一到功能 50 分。本题为候选题，无正式物理基线。
