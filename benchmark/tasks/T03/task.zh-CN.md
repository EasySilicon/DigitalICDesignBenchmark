# T03 · APB4 定时器与中断外设

## 设计需求

实现 32-bit APB4 从设备。本外设不做访问权限区分，合法 `PPROT` 值的功能相同。只接受 4 字节对齐地址。`PREADY` 在 `PSEL && PENABLE` 的 access 阶段为 1，其余为 0；一笔写入只在该阶段的成功上升沿生效。`PSLVERR` 仅在 access 阶段对无效地址或未对齐地址为 1；对合法地址的保留位写入被忽略。有效读的 `PRDATA` 是该沿前的寄存器值；无效读返回 0。

### 时钟与复位

正常寄存器和计数状态仅在 `clk` 上升沿更新。`rst_n` 为异步低有效；拉低后无须等待 `clk` 上升沿，就必须把 `CTRL`、`LOAD`、`COUNT` 和 `pending` 清零，并立即使 `irq=0`。释放 `rst_n` 本身不计数、不提交 APB 事务，正常运行从随后第一个 `clk` 上升沿开始。

## 接口定义

顶层模块 `apb4_timer`。I 为输入，O 为输出。

| 信号名 | I/O | 位宽（bit） | 时钟域 | 说明 |
| --- | --- | --- | --- | --- |
| `clk` | I | 1 | `clk` | 上升沿采样时钟 |
| `rst_n` | I | 1 | `clk` | 异步低有效复位 |
| `PSEL` | I | 1 | `clk` | 外设选中 |
| `PENABLE` | I | 1 | `clk` | 标记访问阶段 |
| `PWRITE` | I | 1 | `clk` | 高电平写，低电平读 |
| `PADDR` | I | 12 | `clk` | APB 字节地址 |
| `PWDATA` | I | 32 | `clk` | APB 写数据 |
| `PSTRB` | I | 4 | `clk` | 每位使能一个写字节 |
| `PPROT` | I | 3 | `clk` | 访问保护属性 |
| `PRDATA` | O | 32 | `clk` | APB 读数据 |
| `PREADY` | O | 1 | `clk` | 访问完成指示 |
| `PSLVERR` | O | 1 | `clk` | 访问错误指示 |
| `irq` | O | 1 | `clk` | 中断请求，由 `pending` 与 `irq_enable` 共同决定 |

## 参数与编码约束

| 偏移 | 名称 | 行为 |
| --- | --- | --- |
| `0x000` | CTRL | RW，bit0 `enable`，bit1 `auto_reload`，bit2 `irq_enable`，其余读 0 |
| `0x004` | LOAD | RW，32-bit 装载值 |
| `0x008` | COUNT | RW，当前 32-bit 倒计数值；可由软件预装 |
| `0x00C` | STATUS | bit0 `pending`，读出；对 bit0 写 1 清除，写 0 不变 |

部分写按 `PSTRB` 逐字节合并；`PSTRB=0` 的写入不更新任何寄存器，也不阻止同沿的计数事件；对 STATUS 只有 `PSTRB[0] && PWDATA[0]` 才清除。`irq = pending && irq_enable`。复位使所有寄存器为 0。每个非复位上升沿，如果沿前 `enable=1` 且 `COUNT>0`，`COUNT` 减 1；如果沿前 `enable=1` 且 `COUNT=0`，置 `pending=1`，`auto_reload=1` 时把 `LOAD` 写入 `COUNT`，否则清 `enable`。同一沿 APB 有非零字节使能的写入字段优先于计数事件对**该字段**的更新；其余字段继续按沿前值运行。因此非零 `PSTRB` 写 COUNT 会覆盖该沿的减 1，写 STATUS 清除会覆盖该沿的置 pending。

## RTL 资源限制

四个寄存器及小型解码/计数逻辑；无 FIFO、ROM 或未声明等待状态。APB4 `PSTRB` 是规格的一部分，不以 APB3 替代。

## 验收与评分规则

公开冒烟测试使用 `public/tb.sv`。在答题工作区根目录执行 `python3 evaluator/public_check.py T03 .`。公开测试不能替代独立验收。

单题满分 **125 分**。功能满分 50 分。获得全部功能分、通过综合和规定的结构检查并取得有效物理测量后，才可获得 PPA 分（最高 70 分）。仅当 PPA 分为正时，按剩余开发时间比例计时间分（最高 5 分）。候选方每项独立交付缺陷扣 5 分，最多扣 10 分，总分最低为 0。

### 分组验收

F 和 P 两类验收项均计入功能分。下表的 75 点原始权重按比例折算为 50 分。

| 组 ID | 刺激与期望 | 原始权重 |
| --- | --- | --- |
| AC-16 | 四个偏移读写、保留位、PSTRB 组合、PPROT 各值以及 STATUS W1C | F 20 |
| AC-17 | COUNT 从 3 到 0、LOAD 为 0/1/任意值、auto reload 开/关；对照逐拍模型 | F 20 |
| AC-18 | pending 设置、保持、清除，irq_en 切换时 irq 组合响应 | F 20 |
| AC-19 | setup 保持多拍不产生副作用；access 才提交；连续两笔 APB 不丢写 | P 10 |
| AC-20 | 异步拉低 `rst_n` 后不等时钟沿即清零寄存器并使 `irq=0`；另测未对齐/未知偏移、终点与 COUNT/STATUS 同沿写入的优先级 | P 5 |

软件模型先根据沿前值计算 timer 变化，再按非零 `PSTRB` 的写入字节和 STATUS W1C 覆盖同名字段；零 `PSTRB` 写入不得阻止该沿的计数事件。变异体包含 setup 提前写、STATUS 写 0 清除、PSTRB 忽略、终点迟一拍、无效地址误答成功。

## 仿真资源与时限

开发时限 **90 分钟**，可用 16 vCPU、40 GiB 内存和 20 GB 可写磁盘。思考、编码、编译、仿真和本地 EDA 计入开发时间。主机准备、排队和独立验收不计时。Token 用量只记录，不设上限。

评测方每个布局种子的物理实现限时 60 分钟，功耗仿真编译另限 20 分钟。
