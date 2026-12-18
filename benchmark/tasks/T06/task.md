# T06 · AXI4-Lite 到 APB4 桥

## 设计需求

实现单时钟的 32-bit AXI4-Lite 从接口到 32-bit APB4 主接口的桥。合法写把 `AWPROT` 传到 `PPROT`，合法读把 `ARPROT` 传到 `PPROT`。AW 与 W 可任意先后到达，各缓存一项，组成一笔写；AR 可独立缓存一项。每个方向最多一笔尚未返回的事务；APB 同时只能执行一笔。读写同时待发时按读写交替轮询，第一次优先写。APB 必须有至少一拍 SETUP，之后保持 ACCESS 到 `PREADY=1`，在等待期间控制、地址和写数据稳定。

### 时钟与复位

正常桥接状态仅在 `clk` 上升沿更新。`rst_n` 为异步低有效；拉低后无须等待 `clk` 上升沿，就必须撤销 AXI 缓存请求、响应有效状态和 APB 在途状态，使复位前事务不能在复位后继续或产生响应。释放 `rst_n` 本身不接受或发出事务，正常运行从随后第一个 `clk` 上升沿开始。

### 地址和响应

合法 aperture 为 `0x0000_0000..0x0000_FFFF` 且 4 字节对齐；不合法请求不访问 APB，返回 AXI `DECERR`。合法 APB `PSLVERR=1` 映射为 `SLVERR`，否则 `OKAY`；出错读数据为 0。写 `WSTRB=0` 返回 `OKAY`，不访问 APB；其余写的 `PSTRB=WSTRB`。读时 `PSTRB=0`。B/R 响应在本端 ready 前保持 valid、resp、data 稳定。复位丢弃未完成请求和响应，不产生复位后的幽灵传输。

### 环境假设

AXI 主设备遵守各通道 valid 保持；APB 从设备最终给出 `PREADY`，可延迟 0–15 个 ACCESS 周期；在 `PREADY` 为 1 的 ACCESS 拍采样 `PRDATA/PSLVERR`。

## 接口定义

顶层模块 `axi4lite_to_apb4_bridge`。I 为输入，O 为输出。

| 信号名 | I/O | 位宽（bit） | 时钟域 | 说明 |
| --- | --- | --- | --- | --- |
| `clk` | I | 1 | `clk` | 上升沿采样时钟 |
| `rst_n` | I | 1 | `clk` | 异步低有效复位 |
| `AWADDR` | I | 32 | `clk` | AXI 写字节地址 |
| `AWPROT` | I | 3 | `clk` | 写访问保护属性 |
| `AWVALID` | I | 1 | `clk` | 写地址通道有效 |
| `AWREADY` | O | 1 | `clk` | 可接收写地址 |
| `WDATA` | I | 32 | `clk` | AXI 写数据 |
| `WSTRB` | I | 4 | `clk` | AXI 逐字节写使能 |
| `WVALID` | I | 1 | `clk` | 写数据通道有效 |
| `WREADY` | O | 1 | `clk` | 可接收写数据 |
| `BRESP` | O | 2 | `clk` | 写响应码 |
| `BVALID` | O | 1 | `clk` | 写响应有效 |
| `BREADY` | I | 1 | `clk` | 主设备可接收写响应 |
| `ARADDR` | I | 32 | `clk` | AXI 读字节地址 |
| `ARPROT` | I | 3 | `clk` | 读访问保护属性 |
| `ARVALID` | I | 1 | `clk` | 读地址通道有效 |
| `ARREADY` | O | 1 | `clk` | 可接收读地址 |
| `RDATA` | O | 32 | `clk` | AXI 读数据，出错时为零 |
| `RRESP` | O | 2 | `clk` | 读响应码 |
| `RVALID` | O | 1 | `clk` | 读响应有效 |
| `RREADY` | I | 1 | `clk` | 主设备可接收读响应 |
| `PADDR` | O | 16 | `clk` | APB 字节地址 |
| `PSEL` | O | 1 | `clk` | 外设选中 |
| `PENABLE` | O | 1 | `clk` | 标记访问阶段 |
| `PWRITE` | O | 1 | `clk` | 高电平写，低电平读 |
| `PWDATA` | O | 32 | `clk` | APB 写数据 |
| `PSTRB` | O | 4 | `clk` | 每位使能一个写字节 |
| `PPROT` | O | 3 | `clk` | 访问保护属性 |
| `PRDATA` | I | 32 | `clk` | APB 读数据 |
| `PREADY` | I | 1 | `clk` | 访问完成指示 |
| `PSLVERR` | I | 1 | `clk` | 访问错误指示 |

## 参数与编码约束

| `BRESP` / `RRESP` | 编码 | 条件 |
| --- | --- | --- |
| `OKAY` | `2'b00` | 访问成功，或合法写请求的 `WSTRB=0` |
| `SLVERR` | `2'b10` | APB 访问完成时 `PSLVERR=1` |
| `DECERR` | `2'b11` | 地址越界或未按 4 字节对齐 |

## RTL 资源限制

仅一深度 AW、W、AR 缓存和必要响应寄存器；不得引入大 FIFO、外部协议转换黑盒或改变总线语义。

## 仿真资源、时限、验收与评分规则

开发时限 **120 分钟**，可用 16 vCPU、40 GiB 内存和 100 GiB 可写磁盘。思考、编码、编译、仿真和本地 EDA 计入开发时间。主机准备、排队和独立验收不计时。Token 用量只记录，不设上限。

公开冒烟测试使用 `public/tb.sv`。在答题工作区根目录执行 `python3 evaluator/public_check.py T06 .`。公开测试不能替代独立验收。评测方每个布局种子的物理实现限时 60 分钟，功耗仿真编译另限 20 分钟。

单题满分 **125 分**。功能满分 50 分。获得全部功能分、通过综合和规定的结构检查并取得有效物理测量后，才可获得 PPA 分（最高 70 分）。仅当 PPA 分为正时，按剩余开发时间比例计时间分（最高 5 分）。候选方每项独立交付缺陷扣 5 分，最多扣 10 分，总分最低为 0。

验收组和分值见[分组验收表](acceptance.md)。隐藏测试使用独立 AXI 主、APB 从记分牌和随机化时延。
