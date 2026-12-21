---
doc_id: DOC-CONSTRAINTS
status: active
authority: normative
owner: rtl-team
---

# 交付和环境

## 交付范围 {#SYN-001}
<!-- ndf: kind=constraint modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

只提交 rtl/ 下的设计源文件和相对路径清单 rtl/filelist.f。每行一个文件，按编译顺序列出，禁止绝对路径、上级目录、符号链接和外部依赖。须包含 dma_2d.sv。

## 综合边界 {#SYN-002}
<!-- ndf: kind=constraint modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

提交可综合的 SystemVerilog。全部寄存器使用 clk 上升沿，不生成内部时钟。禁止锁存器、多驱动、仿真专用逻辑、形式化指令、按工具区分行为的宏和外部文件。

## 输入假设 {#ENV-001}
<!-- ndf: kind=constraint modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

各通道按时序合同交互。只在有效传输时使用对应载荷，功能合同明确规定的组合就绪行为仍须满足。

### ENV · 合法输入

- 行数 1–8，每行 1–128 字节。源和目标步长各为 1–255 字节，均不小于每行字节数。地址运算不溢出。
- 源与所有在途目标的有效字节区间互不重叠，在途目标间的有效字节区间互不重叠。行间空洞允许存在。
- 合法读响应可交错。合法写响应可以乱序。内存按 strobe 更新成功写，失败写整个突发不更新。除队列隔离测试主动扣住指定响应外，环境最终接受并完成请求。
- 单个仿真场景的监视上限为 8,000 个周期。
