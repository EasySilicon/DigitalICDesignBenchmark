---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

四个输入和四个输出均独立使用 valid/ready。每路在时钟上升沿 valid 和 ready 同时为 1 时成交。发送者在 valid 已拉高而未成交时保持 valid 及全部载荷稳定。每个分组有 1 至 4 拍 32 位数据，`in_last` 标识最后一拍。每路在上一个分组最后一拍成交后的下一次成交开始新分组。首拍的 `in_dest` 为非零四位目的掩码，位 i 置位表示该分组须投递到出口 i。后续拍的目的字段忽略，可与首拍不同。

一个分组完整接收后，才可在任何出口开始发出。在每个目的出口发送精确一份，按原输入顺序发送所有拍。每个出口逐拍报告两位输入端口号 `out_source`，并在最后一拍给出 `out_last`。同一个输出一次只能发一个分组，发出首拍后须保持该分组的输出顺序直到最后一拍。多个不同来源的完整分组可竞争同一输出。

低有效异步复位期间，DUT 的全部 valid 和 ready 均为零。复位丢弃所有部分接收、待送和部分发送的分组，释放后可接收新流量。
