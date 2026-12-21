---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 握手与背压

通道在时钟上升沿 `valid && ready` 时成交。发送方在 `valid` 有效且尚未成交时，保持 `valid` 和全部载荷稳定。此后各条款的先后约束以成交为准。

### 在途复位

`rst_n` 为低时清除状态，DUT 输出的所有 valid 和 ready 均为 0。测试平台在复位时清空未决总线事务。复位释放后不再发送或完成被复位取消的描述符，新描述符正常工作。

### ID 生命周期

读、写各有独立的四个 ID。同一方向的 ID 在最终响应成交后才能复用。读响应可跨 ID 交错，一笔突发中的拍按顺序到达，错误拍后内存仍返回该突发的剩余拍。写响应可跨 ID 乱序。

### 并发下限

两队列各连续提供两份单行、每行 16 字节、地址对齐的搬运单，四份搬运单源和目标地址分别独立。内存接受读请求，先暂缓全部读响应。从首个读请求成交起 24 个周期内，必须看到四笔分别属于这四份描述符、使用不同 ID 的读请求成交。之后内存可按任意合法顺序返回响应。
