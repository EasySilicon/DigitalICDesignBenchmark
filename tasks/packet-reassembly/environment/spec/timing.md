---
doc_id: DOC-TIMING
status: active
authority: normative
owner: rtl-team
---

# 时序与握手

## 协议、复位与进度 {#T01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 端口与生命周期

单时钟上升沿采样，valid 和 ready 同为 1 时成交，阻塞期间发送者保持 valid 和载荷。异步低有效复位取消全部事务，复位期间 s_ready=m_valid=0，释放后四个 ID 均空闲，轮询从 0 开始。所有量无符号。下文的拍初状态均指当前采样边沿前的状态。

每个 s_id 独立从空闲进入收集中，再进入封存（等待输出或正在输出），最后回到空闲。每拍可以同时接收一条输入命令、输出一拍并采样独立的 tick。

- s_open=1 为建包，仅在指定 ID 空闲时 s_ready=1。采样 s_tag 和基序号 s_seq，忽略其他载荷。长度未知，尚无字节，计时器清零。即使末拍输出同时成交也要等下一拍才能重用 ID。
- s_open=0 为分片，s_ready 恒为 1。仅当指定 ID 处于收集中且 tag 相同才处理，否则静默丢弃，包括错代、空闲和已封存的分片。tag 可重用，环境保证同一 ID 和 tag 不会冒充另一个同名实例。
- s_ready 对应当前 s_id 和 s_open，即使 s_valid=0 也要符合上述规则。


### 超时

对拍初正在收集的每个 ID，如果本拍首次获得长度或至少增加一个有效位置，计时器归零，优先于 tick。否则每个 tick=1 的边沿累计一次，第 8 次封存为超时（状态 3）。未匹配、上游阻塞、纯重复分片均不刷新。tick 可连续为 1。成功、格式错或冲突优先于超时。建包当拍不计时。
