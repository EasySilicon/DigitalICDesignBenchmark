---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 二维多队列 DMA · 从规格实现 RTL

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

`dma_2d` 接收已经取出的描述符。描述符指定源地址、目标地址、每行字节数、行数，以及源和目标各自的行步长。以 0 为首行，对行 `i`，源和目标起点分别为首地址加 `i × stride`。每行移动连续字节，行与行之间可以跳过任意合法空洞。模块有两个独立的描述符队列。全部端口共享 `clk`。

| 接口 | 说明 |
| --- | --- |
| `cmd` | 队列号、8 位标签、32 位源和目标地址、行数、每行字节数、两组行步长 |
| `rd` | 对齐地址、2 位 ID、突发拍数减 1 |
| `rr` | 读响应的 ID、128 位数据、最后一拍标志和本拍错误 |
| `wr` | 对齐地址、独立的 2 位写 ID、突发拍数减 1、最多四拍数据和逐字节掩码 |
| `wb` | 写响应的 ID 和错误标记，每笔写一次 |
| `done` | 队列、标签、状态、失败行号和成功写入的总字节数 |

数据位 `[8*b +: 8]` 对应一拍中第 `b` 个低地址字节。写请求第 0 拍放载荷最低 128 位，第 0 拍的 strobe 放最低 16 位。写请求整体一次成交。声明拍数以外的写数据和 strobe 不参与更新。

完成状态 `0` 为成功，`1` 为读错误，`2` 为写错误。失败行号从 0 开始，成功时填 0。同一个队列在描述符完成前不会重用该标签，两个队列可以同时使用相同标签。精确位宽及方向见 [接口声明](../public/interface.sv)。


端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|cmd_valid|input|1|unsigned|
|cmd_ready|output|1|unsigned|
|cmd_queue|input|1|unsigned|
|cmd_tag|input|8|unsigned|
|cmd_src|input|32|unsigned|
|cmd_dst|input|32|unsigned|
|cmd_src_stride|input|8|unsigned|
|cmd_dst_stride|input|8|unsigned|
|cmd_rows|input|4|unsigned|
|cmd_row_bytes|input|8|unsigned|
|rd_valid|output|1|unsigned|
|rd_ready|input|1|unsigned|
|rd_id|output|2|unsigned|
|rd_len_m1|output|2|unsigned|
|rd_addr|output|32|unsigned|
|rr_valid|input|1|unsigned|
|rr_ready|output|1|unsigned|
|rr_id|input|2|unsigned|
|rr_data|input|128|unsigned|
|rr_last|input|1|unsigned|
|rr_error|input|1|unsigned|
|wr_valid|output|1|unsigned|
|wr_ready|input|1|unsigned|
|wr_id|output|2|unsigned|
|wr_len_m1|output|2|unsigned|
|wr_addr|output|32|unsigned|
|wr_data|output|512|unsigned|
|wr_strb|output|64|unsigned|
|wb_valid|input|1|unsigned|
|wb_ready|output|1|unsigned|
|wb_id|input|2|unsigned|
|wb_error|input|1|unsigned|
|done_valid|output|1|unsigned|
|done_ready|input|1|unsigned|
|done_queue|output|1|unsigned|
|done_tag|output|8|unsigned|
|done_status|output|2|unsigned|
|done_fail_row|output|3|unsigned|
|done_bytes|output|11|unsigned|
