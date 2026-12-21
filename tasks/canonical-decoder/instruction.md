# 动态规范 Huffman 与历史引用译码器

在 /work 完成设计，顶层为 `canonical_decoder`。依次阅读 [设计目标](spec/intent.md)、[时序](spec/timing.md)、[功能](spec/functions.md)、[约束](spec/constraints.md) 和 [端口](public/interface.sv)。只提交 rtl/。

## SKY130HD 实现与验收

以工作区 /work 为根目录。提交 rtl/ 下的可综合源文件和 rtl/filelist.f，清单按编译顺序逐行填写相对 rtl/ 的路径。顶层 canonical_decoder 的端口必须与 public/interface.sv 一致。不得使用外部文件、仿真专用逻辑或工具相关分支。复位低电平期间执行题面复位约定。

功能 60 分。Verilator 仿真占 45 × r 分，r 为通过场景数除以总场景数。禁止锁存器、多驱动及在提交中加入形式化指令。评分端使用 Yosys Slang 和 Bitwuzla 对复位、握手和本题关键数据行为做 84 步有界检查（含复位）。在合法输入下，断言无反例且能到达受背压后完成传输的目标，另得 15 × r 分。反例、目标未覆盖或提交源码无法展开时无此项分，求解器故障或超时待复核。

仿真全过且形式化检查通过才进行 130 nm 综合。采用 Yosys Slang、ABC、非时钟高扇出网络统一插入 12 路缓冲树、OpenSTA，SKY130 HD TT 1.8 V 25 °C。时钟周期 12 ns，数据输入与输出延迟各 1 ns，输入转换 0.1 ns，输出负载 10 fF，setup 不确定度 0.2 ns。输入活动率 0.1，占空比 0.5。

综合后 setup WNS 低于零或设计无法映射则 PPA 得零。面积、固定负载完成时间、估算功耗依次占 15、15、10 分。时间为测得周期数乘以（约束周期 − setup WNS）。每项按权重乘 min(1, 0.30 × 同工艺参考值 / 实测值)。满分 100，验收止于综合后网表。

默认 Harbor 评分下，参考实现自比 72 分。评分前先检查单时钟结构，若不符合要求，整题得零分。
