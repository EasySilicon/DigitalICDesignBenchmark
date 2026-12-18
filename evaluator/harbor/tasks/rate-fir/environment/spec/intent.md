---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 可变采样率定点 FIR

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `rate_fir`，功能为可变采样率定点 FIR。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|cfg_valid|input|1|unsigned|
|cfg_ready|output|1|unsigned|
|cfg_op|input|2|unsigned|
|cfg_index|input|3|unsigned|
|cfg_value|input|12|signed|
|in_valid|input|1|unsigned|
|in_ready|output|1|unsigned|
|in_sample|input|12|signed|
|out_valid|output|1|unsigned|
|out_ready|input|1|unsigned|
|out_sample|output|16|signed|
