---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 传输

在 clk 上升沿，当一端的 valid 与 ready 同为 1 时传输。rst_n 低有效异步复位，立即清除所有数据和保存点，取消待返回的响应，令 cmd_ready、rsp_valid 为 0。释放复位即可接收命令。输入停顿期间上游保持有效命令及所有字段，复位可中断。无效时各负载字段任意。下游可以任意停顿。

复位外每拍 cmd_ready 必须等于 `!rsp_valid || rsp_ready`。命令在接收沿原子生效，紧接着的周期必须给出唯一响应，最早在下一上升沿传输。响应阻塞时保持 valid 和全部字段稳定。可在旧响应传输沿接收新命令，新命令观察此前全部成功操作的结果。允许 tag 重复。空拍不得产生响应。
