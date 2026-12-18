# T16 · Dual-stream sparse multiply-accumulate

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module sparse_mac (
    input  logic        clk, rst_n,
    input  logic        job_valid,
    output logic        job_ready,
    input  logic [4:0]  job_rows,
    input  logic [5:0]  job_b_count,
    input  logic [6:0]  job_a0_count, job_a1_count,
    input  logic        b_valid,
    output logic        b_ready,
    input  logic [3:0]  b_col,
    input  logic signed [7:0] b_value,
    input  logic        a0_valid,
    output logic        a0_ready,
    input  logic [3:0]  a0_row, a0_col,
    input  logic signed [7:0] a0_value,
    input  logic        a1_valid,
    output logic        a1_ready,
    input  logic [3:0]  a1_row, a1_col,
    input  logic signed [7:0] a1_value,
    output logic        out_valid,
    input  logic        out_ready,
    output logic [3:0]  out_row,
    output logic signed [15:0] out_value,
    output logic        out_last
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Apply reset across a rising edge.

One job at a time has 1–16 rows, 0–32 B entries and 0–64 entries each on A0 and A1. Data starts after job acceptance. Streams interleave independently. Rows are in range and columns are 0–15. Entries are signed 8-bit. Sum B by column including repeats. For each row sum every A value times its column sum across both streams including repeated coordinates. Compute exactly and clamp once to signed 16-bit. After all inputs are processed output each row once in ascending order including empty rows as zero, marking the last. Start a new job after retirement.

Each empty A input must accept an item even if B pauses waiting for both. With B loaded, output ready and the two streams continuously supplying opposite row parities, accept 32 items from each within 40 cycles including the first A transfer. Same-parity collisions and same-row updates must be correct. Reset discards pending work.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover column sums, repeated coordinates, precision and saturation, empty rows and order. Protocol groups cover intake and throughput (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
