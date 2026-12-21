---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 四入四出多播分组交换机

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `multicast_switch`，功能为四入四出多播分组交换机。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|in_valid|input|4|unsigned|
|in_ready|output|4|unsigned|
|in_data|input|128|unsigned|
|in_last|input|4|unsigned|
|in_dest|input|16|unsigned|
|out_valid|output|4|unsigned|
|out_ready|input|4|unsigned|
|out_data|output|128|unsigned|
|out_last|output|4|unsigned|
|out_source|output|8|unsigned|
