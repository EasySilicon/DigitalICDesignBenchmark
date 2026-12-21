# T09 ACT4 inputs / T09 的 ACT4 输入

The workspace includes 45 prebuilt RV32I and Zicsr test programs. Run
`python3 evaluator/verify_act4_artifacts.py` in the workspace to check the
[ELF inventory](../../../evaluator/act4_elfs/MANIFEST.json), configuration hashes
and memory bounds. The [Sail results](../../../evaluator/act4_elfs/SAIL_RESULTS.json)
record the reference execution for each program. No compiler download is required.

本目录固定 RV32I + Zicsr、单 hart、M-mode 启动、256 KiB 外部镜像和
`0x8003_F000` 的 `tohost`。这 45 个程序已编译并经 Sail 0.14.1 验证。
在工作区运行上面的命令即可核验配置、ELF 哈希和内存范围。
特权指令测试未启用，有限的 M-mode CSR 和异常集合另有独立用例。

The configuration files are derived from the CV32E20 sample in ACT4
`4a42cbd3756259bbc1f92a7d816bc2fd2bd551cb`. The upstream sample permits
Apache-2.0 WITH SHL-2.1. This distribution elects Apache-2.0.
See the [license](../../../evaluator/act4_elfs/LICENSE-APACHE) and source notices in each file.
