---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 动态规范 Huffman 与历史引用译码器

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `canonical_decoder`，功能为动态规范 Huffman 与历史引用译码器。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|s_valid|input|1|unsigned|
|s_ready|output|1|unsigned|
|s_data|input|8|unsigned|
|s_last|input|1|unsigned|
|m_valid|output|1|unsigned|
|m_ready|input|1|unsigned|
|m_data|output|8|unsigned|
|done_valid|output|1|unsigned|
|done_ready|input|1|unsigned|
|done_status|output|2|unsigned|
|done_bytes|output|9|unsigned|
