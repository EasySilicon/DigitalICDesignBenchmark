---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 双请求方 SECDED 存储与巡检控制器

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `ecc_scrub_store`，功能为双请求方 SECDED 存储与巡检控制器。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|req_valid|input|2|unsigned|
|req_ready|output|2|unsigned|
|req_op|input|4|unsigned|
|req_addr|input|12|unsigned|
|req_wdata|input|64|unsigned|
|req_flip|input|78|unsigned|
|req_tag|input|16|unsigned|
|rsp_valid|output|2|unsigned|
|rsp_ready|input|2|unsigned|
|rsp_status|output|4|unsigned|
|rsp_rdata|output|64|unsigned|
|rsp_tag|output|16|unsigned|
|scrub_enable|input|1|unsigned|
|scrub_step|output|1|unsigned|
|scrub_addr|output|6|unsigned|
|scrub_status|output|2|unsigned|
