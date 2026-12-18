---
doc_id: DOC-INTENT
status: active
authority: normative
owner: rtl-team
---

# 双输入稀疏矩阵向量乘加

## 设计目标与端口 {#INTENT-001}
<!-- ndf: kind=architecture modality=must refinement=L0 domain=core status=active -->

实现单时钟模块 `sparse_mac`，功能为双输入稀疏矩阵向量乘加。本题没有可配置的顶层参数。

端口声明见 [interface.sv](../public/interface.sv)，结构化定义见 [interface.json](../public/interface.json)。

|端口|方向|位数|符号|
|---|---|---:|---|
|clk|input|1|unsigned|
|rst_n|input|1|unsigned|
|job_valid|input|1|unsigned|
|job_ready|output|1|unsigned|
|job_rows|input|5|unsigned|
|job_b_count|input|6|unsigned|
|job_a0_count|input|7|unsigned|
|job_a1_count|input|7|unsigned|
|b_valid|input|1|unsigned|
|b_ready|output|1|unsigned|
|b_col|input|4|unsigned|
|b_value|input|8|signed|
|a0_valid|input|1|unsigned|
|a0_ready|output|1|unsigned|
|a0_row|input|4|unsigned|
|a0_col|input|4|unsigned|
|a0_value|input|8|signed|
|a1_valid|input|1|unsigned|
|a1_ready|output|1|unsigned|
|a1_row|input|4|unsigned|
|a1_col|input|4|unsigned|
|a1_value|input|8|signed|
|out_valid|output|1|unsigned|
|out_ready|input|1|unsigned|
|out_row|output|4|unsigned|
|out_value|output|16|signed|
|out_last|output|1|unsigned|
