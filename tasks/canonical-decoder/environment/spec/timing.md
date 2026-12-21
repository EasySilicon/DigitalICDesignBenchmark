---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 接口

所有通道在 clk 上升沿 valid 与 ready 同时为 1 时成交。发送方被阻塞时保持 valid 和载荷。低有效异步复位取消所有状态、待交付字节和完成通知，期间 s_ready、m_valid、done_valid 必须为零。释放后从新帧开始。

每帧至少一个输入字节，s_last 仅标记末字节。无长度侧带。输入可任意间断，输出和完成通知均可任意背压。每帧产生一次完成通知，必须在输入末字节和全部应输出数据都成交后的下一拍或更晚提出。仅在通知成交后的下一拍起允许接收下一帧。不得依赖下一帧到来才能完成本帧。


### T1 进度

从复位释放或上一通知成交的下一拍起，上游持续提供本帧全部字节，下游持续就绪时，从首次提出至完成通知成交最多 64 + 16 × 输入字节数 + 2 × 输出字节数 拍（含两端）。有停顿时每个输入空拍（末字节成交前 s_valid=0）及每个 m_ready=0 或 done_ready=0 的拍各可延长一拍。持续就绪时同一条复制从首字节成交至最后一字节成交每拍必须成交一个字节。性能负载统计一组无外部停顿的长帧从首次提出至通知成交的总拍数，包含头部解码时间。
