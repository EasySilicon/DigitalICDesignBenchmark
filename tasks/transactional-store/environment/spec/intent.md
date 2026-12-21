---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 嵌套事务存储器

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `transactional_store`，功能为嵌套事务存储器。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|cmd_valid|input|1|unsigned|
|cmd_ready|output|1|unsigned|
|cmd_op|input|3|unsigned|
|cmd_tag|input|8|unsigned|
|cmd_dst|input|4|unsigned|
|cmd_src|input|4|unsigned|
|cmd_arg|input|4|unsigned|
|cmd_data|input|8|unsigned|
|cmd_mask|input|8|unsigned|
|cmd_expect|input|8|unsigned|
|rsp_valid|output|1|unsigned|
|rsp_ready|input|1|unsigned|
|rsp_tag|output|8|unsigned|
|rsp_data|output|8|unsigned|
|rsp_status|output|3|unsigned|
|rsp_depth|output|2|unsigned|
|rsp_dirty|output|16|unsigned|
