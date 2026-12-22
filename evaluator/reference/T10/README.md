# T10 参考实现

冻结材料包含四份 RTL 和 `rtl/files.f`；逻辑、流水线与接口按本版本固定。按
`evaluator/physical/aggregate.py` 的 `source_hash()` 计算，源码身份为
`423e718efeec3f55f7f4857ee570df46f27584b090f0a133174e355c23e07670`；
逐文件 SHA-256 见 [`qualification.json`](qualification.json)。

参考实现按 `exact-dot-v1` 严格精度通过了 2,898 个矩阵块的功能验收、运行中复位测试和 256-PE 结构检查。

[PPA 评测](../../../benchmark/tasks/T10/ppa.md)采用以下测量范围。
面积计入全部外围单元和 256 个 PE 的实际叶单元；能耗使用相同的 200 块门级
激励，计入外围、PE 和输入负载充放电；时序只采用 PE 内部寄存器路径的
布线后 setup/hold，不混入外围或跨边界的理想连线时序。

外围采用映射后、引脚电容和零线长的功耗模型，没有全阵列 CTS 或布局布线。
三种子参考资格已由 `evaluator/physical/T10/measure.py` 核验，正式数值登记在
唯一的 [`benchmark/ppa-baselines.json`](../../../benchmark/ppa-baselines.json)
的 `tasks.T10`；原始证据保存在仓库外。参考自评分为 35/70，计分公式不变。
历史单 PE 成绩保持其原测量口径，不能与全设计面积或能耗交叉归一化。
