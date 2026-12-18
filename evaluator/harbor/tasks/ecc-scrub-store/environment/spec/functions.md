---
doc_id: DOC-FUNCTIONS
status: active
authority: normative
owner: rtl-team
---

# 功能规格

## 数据、状态与可观察结果 {#F01}
<!-- ndf: kind=requirement modality=must refinement=L1 domain=core status=active refines=INTENT-001 -->

### 读写与注入

每个地址存储一个 32 位字及其 39 位 SECDED 码字。命令 op 为 0 读、1 写、2 注入。写入用 req_wdata 重新编码。注入将原始码字与 req_flip 按位异或并保存。写和注入返回状态 0 和数据 0，保留请求 tag。未写过的零字也可读、巡检或注入。op 为 3 时无存储副作用，返回状态 3 和数据 0。

Hamming 位置为 1 到 38，分别映射到码字位 0 到 37。位置 1、2、4、8、16、32 为偶校验位。数据从 bit 0 起顺序填入其余位置。码字位 38 为覆盖其余 38 位的总偶校验位。

读取返回状态 0 和原数据表示干净，状态 1 和纠正后的数据表示可纠正，状态 2 和数据 0 表示不可纠正。普通读取无回写。设 syndrome 为六个 Hamming 校验结果构成的非负整数，overall 为码字 39 位异或。两者都为零表示干净。overall 为 1 且 syndrome 为 0 或 1–38 时纠正总校验位或对应 Hamming 位置。其余情况判为不可纠正。对任意注入位掩码都按此规则解码，SECDED 的标准纠错保证适用于单、双比特错误。


### 后台巡检与碰撞

巡检地址按 0 到 63 循环。若 scrub_enable 为 1、系统已退出复位且本拍该地址所在 bank 没有成交的前台请求，本拍 scrub_step 为 1，scrub_addr 为本次巡检地址，scrub_status 是对其原始码字的解码状态。上升沿提交的巡检只回写状态 1 的校正码字。状态 0、2 均保留原码字。巡检后地址加一并回绕。无法巡检的拍保持当前地址，scrub_step 为 0，scrub_status 在这种拍不用比较。

不同 bank 的巡检与前台工作可同拍执行。同 bank 的前台请求优先，即使其地址和当前巡检地址不同。请求已给到但因背压未成交时，允许后台巡检。每条响应必须反映对应请求成交时的原子结果。允许背压及无穷前台争用，巡检进度只在本条规定允许时推进。
