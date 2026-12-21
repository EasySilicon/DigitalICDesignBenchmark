---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 时序和背压

所有通道以 `clk` 的上升沿为准，valid 与 ready 同为 1 时成交。发送方在停顿期间保持 valid 和载荷。无包长侧带，s_last 标记外部输入帧的最后一字节。输出数据以完成通知划分帧，完成通知与其他通道同样可被背压。DUT 低有效异步复位取消当前帧并丢弃未成交的输出和通知。复位期间 s_ready、m_valid、done_valid 均为 0。环境在复位后发送新帧。


### 连续复制

在 m_ready 始终为 1、尚未触及输出上限的条件下，合法距离或重复操作数成交后，首个该操作的输出最迟 8 拍内成交。在这之后同一操作产生的全部字节须逐拍连续成交。环境会对多个有效长度、距离和环形回绕位置检查这一要求。
