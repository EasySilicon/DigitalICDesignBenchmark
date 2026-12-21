---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

所有通道在 `clk` 上升沿以 `valid && ready` 成交。发送端必须在阻塞期间保持有效及载荷稳定。低有效复位取消在途任务。复位期间 DUT 的所有 ready 和 valid 为零。
### 并发条件

- 任务开始后，即使向量 B 尚未发完，空闲的 A0、A1 入口各须能独立接收至少一项。环境可能等两项成交再继续发送 B，DUT 须能前进。
- 行号奇偶可由实现用于分 bank。B 就绪后，在两个入口持续提供不同奇偶行、各 32 项且输出始终就绪时，从首个 A 成交起 40 个时钟内应接收完 64 个 A 项。包含同奇偶和同一行的组合必须正确计算，不要求每拍成交两项。
- 各入口独立施加背压。结果背压可能持续任意有限时长，复位时可丢弃剩余项。
