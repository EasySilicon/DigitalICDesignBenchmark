# T12 · 32 到 64 位突发转换桥

实现可综合顶层 `burst_width_bridge`。以下声明规定端口。低有效复位期间不进行传输。开发时限 120 分钟，16 vCPU、40 GiB 内存、100 GiB 可写磁盘。

```systemverilog
module burst_width_bridge (
    input  logic         clk, rst_n,
    input  logic         cmd_valid,
    output logic         cmd_ready,
    input  logic [1:0]   cmd_tag,
    input  logic         cmd_write,
    input  logic [31:0]  cmd_addr,
    input  logic [1:0]   cmd_words_m1,
    input  logic [127:0] cmd_data,
    input  logic [15:0]  cmd_strb,
    output logic         req_valid,
    input  logic         req_ready,
    output logic [1:0]   req_tag, req_index,
    output logic         req_write,
    output logic [31:0]  req_addr,
    output logic [63:0]  req_data,
    output logic [7:0]   req_strb,
    input  logic         rsp_valid,
    output logic         rsp_ready,
    input  logic [1:0]   rsp_tag, rsp_index,
    input  logic [63:0]  rsp_data,
    input  logic         rsp_error,
    output logic         done_valid,
    input  logic         done_ready,
    output logic [1:0]   done_tag,
    output logic [127:0] done_data,
    output logic         done_error
);
endmodule
```

## 协议合同

所有通道在 `clk` 上升沿且 valid 和 ready 同时为 1 时成交。发送者在 valid 已拉高且未成交时保持 valid 和全部载荷稳定。低有效异步复位 `rst_n` 清空在途状态。复位期间 DUT 的 valid 和 ready 全为 0；环境同时丢弃未返回的旧事务。复位释放后不得出现旧请求或完成。

上游 `cmd` 一次交付一个逻辑突发，包含 1 至 4 个连续 32 位字，字数为 `cmd_words_m1 + 1`。地址低两位为零，合法请求的地址范围不发生 32 位回绕。4 个标签独立跟踪，一个标签从上游接收直到其 `done` 成交一直占用。允许驱动方提前提出重用同标签的命令，控制器须等旧命令的完成沿之后才接受该命令。

后端 `req` 以单个 64 位拍为单位传输，同标签按地址递增发出，每拍用索引 `req_index` 标识，索引从零开始。不同标签可交错。后端在请求成交的下一拍或更晚返回一次 `rsp`，标签和索引与请求对应。同一标签的响应也可乱序。环境最终接收请求并给出响应。

`done` 按上游命令接收顺序逐项返回。后端响应尚未全部成交的命令不可完成。较老命令卡在后端响应或完成通道时，较年轻命令仍可发出并收到响应。在连续提供四个不同标签的对齐单字读、后端一直 ready 且暂不返回时，从首条命令成交沿起 16 周期内须观察到四个标签对应的读拍均成交。

## 功能合同

`cmd_data[32*i +: 32]` 对应地址 `cmd_addr+4*i`，`cmd_strb[4*i +:4]` 是该字的四个字节使能。拍内最低位对应最低字节地址。后端请求覆盖集合由逻辑突发覆盖的所有连续、8 字节对齐的存储拍组成。即使某个写拍的使能为零也须发出并等待响应。

例如从地址 `0x0FFC` 写三个字，发出 `0x0FF8` 与 `0x1000` 两拍。前一拍高半字含第一个字，后一拍低、高半字分别包含第二、第三个字。拍内未覆盖位置的使能须为 0，写数据中未使能的字节忽略。读请求的 `req_strb` 须为 0。

读完成时，把响应中的目标字按原逻辑顺序放在 `done_data` 的低位，尾部未覆盖字置零。失败读拍所覆盖的字也置零，成功拍仍保留。写完成的 `done_data` 为零。写响应失败只影响该拍，其他拍均继续执行；环境对错误写拍不提交其任何字节。任一拍返回错误即令对应完成的 `done_error=1`。所有响应必须收齐，错误不取消余下请求。

## 交付和验收

提交 `rtl/`、相对路径清单 `rtl/files.f`、独立自检环境 `verif/`、可执行 `run.sh` 和说明设计取舍与 PPA 探索的 `README.md`。运行自检生成 `results.json`。遵循项目通用交付约定。

[验收计划](acceptance.md)中 F 组共 60 点，P 组共 15 点，合计归一到功能 50 分。本题为候选题，无正式物理基线。
