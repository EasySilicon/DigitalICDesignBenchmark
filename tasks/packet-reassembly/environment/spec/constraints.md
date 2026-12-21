---
doc_id: DOC-CONSTRAINTS
status: active
authority: normative
owner: rtl-team
---

# 交付和环境

## 交付范围 {#SYN-001}
<!-- ndf: kind=constraint modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

只提交 rtl/ 下的设计源文件和相对路径清单 rtl/filelist.f。每行一个文件，按编译顺序列出，禁止绝对路径、上级目录、符号链接和外部依赖。

## 综合边界 {#SYN-002}
<!-- ndf: kind=constraint modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

提交可综合的 SystemVerilog。全部寄存器使用 clk 上升沿，不生成内部时钟。禁止锁存器、多驱动、仿真专用逻辑、形式化指令、按工具区分行为的宏和外部文件。

## 输入假设 {#ENV-001}
<!-- ndf: kind=constraint modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

各通道按时序合同交互。只在有效传输时使用对应载荷，功能合同明确规定的组合就绪行为仍须满足。
