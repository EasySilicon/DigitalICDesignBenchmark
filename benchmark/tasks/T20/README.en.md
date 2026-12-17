# T20 · Nested transactional store

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module transactional_store (
    input logic clk, rst_n,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [2:0] cmd_op,
    input logic [7:0] cmd_tag,
    input logic [3:0] cmd_dst, cmd_src, cmd_arg,
    input logic [7:0] cmd_data, cmd_mask, cmd_expect,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic [7:0] rsp_tag, rsp_data,
    output logic [2:0] rsp_status,
    output logic [1:0] rsp_depth,
    output logic [15:0] rsp_dirty
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

Sixteen bytes start at zero in base layer zero. Accept exactly when the response slot is empty or retiring. Each command commits atomically on acceptance and produces exactly one response the next cycle. A replacement observes prior changes. Tags may repeat. Return tag, status, resulting depth and current dirty bitmap. Each non-base layer can dirty eight distinct destinations, counted even for unchanged values or self-copy. Zero masks add none. Base dirty is always empty. Masked updates replace selected bits only.

Op 0 reads dst from arg levels up, reporting 2 if unavailable. Op 1 writes data. Op 2 compares selected bits against expect and reports 4 on mismatch, otherwise writes. Op 3 copies arg bytes from src to dst with both addresses wrapping modulo 16, using pre-command values for all bytes. Length outside 1–8 gives 3. Op 4 begins an inherited child with empty dirty set, reporting 2 at depth three. Op 5 merges into parent with union of dirty sets for non-base parents. Op 6 aborts arg layers (1 through current depth). Missing parent or invalid abort gives 2. Op 7 gives 1.

After operation checks, quota overflow gives 5. All failures preserve all state. Success status is 0. Reads return the requested byte. Successful writes, compare-and-swap and copies, and failed comparisons return the full old destination byte. Other responses return zero. Asynchronous reset clears all layers and responses.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover masks and CAS, overlapping copy, history and abort, atomic quota checks. Protocol groups cover response replacement (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
