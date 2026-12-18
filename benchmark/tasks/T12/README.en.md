# T12 · 32-to-64-bit burst bridge

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module burst_width_bridge (
    input  logic         clk, rst_n,
    input  logic         cmd_valid,
    output logic         cmd_ready,
    input  logic [1:0]   cmd_tag,
    input  logic         cmd_write,
    input  logic [31:0]  cmd_addr,
    input  logic [1:0]   cmd_words_m1,
    input  logic [127:0] cmd_data,
    input  logic [15:0]  cmd_strb,
    output logic         req_valid,
    input  logic         req_ready,
    output logic [1:0]   req_tag, req_index,
    output logic         req_write,
    output logic [31:0]  req_addr,
    output logic [63:0]  req_data,
    output logic [7:0]   req_strb,
    input  logic         rsp_valid,
    output logic         rsp_ready,
    input  logic [1:0]   rsp_tag, rsp_index,
    input  logic [63:0]  rsp_data,
    input  logic         rsp_error,
    output logic         done_valid,
    input  logic         done_ready,
    output logic [1:0]   done_tag,
    output logic [127:0] done_data,
    output logic         done_error
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

A command covers 1–4 consecutive 32-bit words (cmd_words_m1 + 1) starting at a word-aligned address without wrap. Word i occupies bits 32i through 32i+31 and four corresponding byte strobes, low address first. Issue each intersecting aligned 64-bit beat exactly once in increasing address order per tag, indexed from zero. Issue even zero-mask writes. Clear uncovered strobes and all read strobes. Disabled write data is ignored.

The backend eventually accepts and responds once per beat, no earlier than the next cycle, matching tag and index in any order. Failed writes commit no bytes. Continue after errors. Return read words in logical order with failed words and unused positions zero. Return zero for writes and OR the beat errors. Retire in command order after all responses. A tag is busy through its completion transfer even if its next command is presented early. A delayed older response or completion must allow younger traffic. With four distinct aligned single reads, backend always ready and responses held, issue all four within 16 cycles including first command acceptance.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover read indices, masked writes, response reconstruction, errors and retirement. Protocol groups cover four-tag overlap and reuse (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
