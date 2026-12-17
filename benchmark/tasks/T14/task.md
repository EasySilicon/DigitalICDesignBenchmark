# T14 · 双端口 ECC 巡检存储

实现可综合顶层 `ecc_scrub_store`。以下声明规定端口。低有效复位期间不进行传输。开发时限 120 分钟，16 vCPU、40 GiB 内存、100 GiB 可写磁盘。

```systemverilog
module ecc_scrub_store (
    input  logic        clk, rst_n,
    input  logic [1:0]  req_valid,
    output logic [1:0]  req_ready,
    input  logic [3:0]  req_op,
    input  logic [11:0] req_addr,
    input  logic [63:0] req_wdata,
    input  logic [77:0] req_flip,
    input  logic [15:0] req_tag,
    output logic [1:0]  rsp_valid,
    input  logic [1:0]  rsp_ready,
    output logic [3:0]  rsp_status,
    output logic [63:0] rsp_rdata,
    output logic [15:0] rsp_tag,
    input  logic        scrub_enable,
    output logic        scrub_step,
    output logic [5:0]  scrub_addr,
    output logic [1:0]  scrub_status
);
endmodule
```

## 接口与行为

### T01 · 时钟、复位、背压

全部操作使用 `clk` 上升沿。每一路的 `valid && ready` 表示本拍成交。各发送方在未成交时保持 valid 和全部载荷。低有效异步复位取消全部在途请求和响应，把可见存储恢复为全零，两个 bank 的仲裁偏好恢复为请求方 0，巡检地址恢复为 0。复位时所有 DUT valid、req_ready 和 scrub_step 均为零。

### T02 · 两路请求与响应

每个请求方最多有一个已成交但尚未交付的响应。其响应和新请求可以在同一个上升沿成交。响应最迟在请求成交后 5 拍内有效，且携带对应 tag。接收方背压不推迟 valid 首次拉高。请求方 0 的字段在向量低位，例如 `req_addr[5:0]`。请求方 1 的对应字段紧随其后。

### T03 · Bank 仲裁

地址最低位选 bank。只要各自响应槽可用，不同 bank 的两个请求同拍成交。同 bank 每拍最多成交一笔，每个 bank 单独仲裁。在两请求均可接受且冲突时选择该 bank 当前偏好的请求方。每次该 bank 成交后，偏好改为本次未选中的请求方。响应槽不可用的请求方不参与仲裁。

### F01 · 读写与注入

每个地址存储一个 32 位字及其 39 位 SECDED 码字。命令 op 为 0 读、1 写、2 注入。写入用 req_wdata 重新编码。注入将原始码字与 req_flip 按位异或并保存。写和注入返回状态 0 和数据 0，保留请求 tag。未写过的零字也可读、巡检或注入。op 为 3 时无存储副作用，返回状态 3 和数据 0。

Hamming 位置为 1 到 38，分别映射到码字位 0 到 37。位置 1、2、4、8、16、32 为偶校验位。数据从 bit 0 起顺序填入其余位置。码字位 38 为覆盖其余 38 位的总偶校验位。

读取返回状态 0 和原数据表示干净，状态 1 和纠正后的数据表示可纠正，状态 2 和数据 0 表示不可纠正。普通读取无回写。设 syndrome 为六个 Hamming 校验结果构成的非负整数，overall 为码字 39 位异或。两者都为零表示干净。overall 为 1 且 syndrome 为 0 或 1–38 时纠正总校验位或对应 Hamming 位置。其余情况判为不可纠正。对任意注入位掩码都按此规则解码，SECDED 的标准纠错保证适用于单、双比特错误。

### F02 · 后台巡检与碰撞

巡检地址按 0 到 63 循环。若 scrub_enable 为 1、系统已退出复位且本拍该地址所在 bank 没有成交的前台请求，本拍 scrub_step 为 1，scrub_addr 为本次巡检地址，scrub_status 是对其原始码字的解码状态。上升沿提交的巡检只回写状态 1 的校正码字。状态 0、2 均保留原码字。巡检后地址加一并回绕。无法巡检的拍保持当前地址，scrub_step 为 0，scrub_status 在这种拍不用比较。

不同 bank 的巡检与前台工作可同拍执行。同 bank 的前台请求优先，即使其地址和当前巡检地址不同。请求已给到但因背压未成交时，允许后台巡检。每条响应必须反映对应请求成交时的原子结果。允许背压及无穷前台争用，巡检进度只在本条规定允许时推进。

## 交付和验收

提交 `rtl/`、相对路径清单 `rtl/files.f`、独立自检环境 `verif/`、可执行 `run.sh` 和说明设计取舍与 PPA 探索的 `README.md`。运行自检生成 `results.json`。遵循项目通用交付约定。

[验收计划](acceptance.md)中 F 组共 60 点，P 组共 15 点，合计归一到功能 50 分。本题为候选题，无正式物理基线。
