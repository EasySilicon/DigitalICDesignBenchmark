---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 四路乱序分片重组与校验

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `packet_reassembly`，功能为四路乱序分片重组与校验。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|tick|input|1|unsigned|
|s_valid|input|1|unsigned|
|s_ready|output|1|unsigned|
|s_id|input|2|unsigned|
|s_tag|input|4|unsigned|
|s_open|input|1|unsigned|
|s_seq|input|8|unsigned|
|s_data|input|32|unsigned|
|s_keep|input|4|unsigned|
|s_end|input|1|unsigned|
|m_valid|output|1|unsigned|
|m_ready|input|1|unsigned|
|m_id|output|2|unsigned|
|m_tag|output|4|unsigned|
|m_status|output|2|unsigned|
|m_data|output|16|unsigned|
|m_keep|output|2|unsigned|
|m_last|output|1|unsigned|
|m_crc|output|8|unsigned|
