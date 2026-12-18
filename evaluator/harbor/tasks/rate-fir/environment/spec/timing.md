---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

所有通道在 `clk` 上升沿以 `valid && ready` 成交。发送端必须在阻塞期间保持有效及载荷稳定。低有效复位取消在途结果及配置提交，复位期间 DUT 的所有 ready 和 valid 为零。复位后系数 0 为 256，其余为零，历史样本为零，输出因子为 1。样本与系数均为有符号 12 位，系数以比例 1/256 解释。
### 吞吐与计分

输入、配置及输出可同沿成交。默认 D=1 时，连续供给且结果一直就绪时，处理 64 个样本从首个输入成交到最后一个输出成交不得超过 69 个周期。环境可能在任意时候令输出暂时堵塞。

评分核对公开接口、隐藏功能和协议，并使用固定 PPA 负载比较性能。性能使用两段无背压连续流，一个非零八抽头配置，每段 128 个样本，D 分别为 1 和 2。计时从各段首个输入成交到末个预期输出成交，合并两段周期。
