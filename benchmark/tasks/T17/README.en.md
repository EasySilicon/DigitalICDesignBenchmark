# T17 · Programmable decimating FIR

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module rate_fir (
    input  logic        clk, rst_n,
    input  logic        cfg_valid,
    output logic        cfg_ready,
    input  logic [1:0]  cfg_op,
    input  logic [2:0]  cfg_index,
    input  logic signed [11:0] cfg_value,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic signed [11:0] in_sample,
    output logic        out_valid,
    input  logic        out_ready,
    output logic signed [15:0] out_sample
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Apply reset across a rising edge.

Eight signed 12-bit coefficients and signed 12-bit samples start with zero history, C[0]=256, remaining taps zero, D=1. Op 0 writes shadow tap cfg_index, op 1 sets shadow D to 1–8, op 2 snapshots the full shadow configuration. A sample accepted with commit uses the old settings. Apply the snapshot on the next accepted sample. Only one commit may pend. Stall configuration if necessary, protect the pending snapshot and retain shadow values after activation.

Retain all accepted samples across updates, including skipped samples. For sample n sum C[k] times X[n−k] exactly for k=0..7 using the selected configuration. Divide by 256, round nearest with ties to even for both signs and clamp to signed 16-bit. Emit the first accepted sample after reset and each activation sample, then every D accepted samples in order. Only accepted samples advance phase. Support simultaneous configuration, input and output. With default settings, continuous input and no output stalls, transfer 64 samples through final output within 69 cycles including the first input.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover tap history, rounding and saturation, commit snapshot, phase. Protocol groups cover throughput and configuration overlap (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
