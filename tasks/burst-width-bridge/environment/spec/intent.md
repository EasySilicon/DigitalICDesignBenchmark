---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 32 到 64 位突发宽度转换桥

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `burst_width_bridge`，功能为32 到 64 位突发宽度转换桥。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|cmd_valid|input|1|unsigned|
|cmd_ready|output|1|unsigned|
|cmd_tag|input|2|unsigned|
|cmd_write|input|1|unsigned|
|cmd_addr|input|32|unsigned|
|cmd_words_m1|input|2|unsigned|
|cmd_data|input|128|unsigned|
|cmd_strb|input|16|unsigned|
|req_valid|output|1|unsigned|
|req_ready|input|1|unsigned|
|req_tag|output|2|unsigned|
|req_index|output|2|unsigned|
|req_write|output|1|unsigned|
|req_addr|output|32|unsigned|
|req_data|output|64|unsigned|
|req_strb|output|8|unsigned|
|rsp_valid|input|1|unsigned|
|rsp_ready|output|1|unsigned|
|rsp_tag|input|2|unsigned|
|rsp_index|input|2|unsigned|
|rsp_data|input|64|unsigned|
|rsp_error|input|1|unsigned|
|done_valid|output|1|unsigned|
|done_ready|input|1|unsigned|
|done_tag|output|2|unsigned|
|done_data|output|128|unsigned|
|done_error|output|1|unsigned|
