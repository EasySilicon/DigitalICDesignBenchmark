# T14 · Dual-port SECDED memory with scrubbing

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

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

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

Two requesters use low slices for port zero. Address bit zero selects the bank. Each port has one outstanding response, replaceable on retirement. Assert its tagged response within five cycles independent of readiness. Accept both eligible requests to different banks and one per contested bank. Each bank initially favors port zero and favors the opposite requester after every grant. Ignore blocked ports in arbitration. Asynchronous reset restores zero memory, initial preferences and scrub pointer zero, with scrub_step low.

Op 0 reads, 1 writes a freshly encoded word, 2 XORs req_flip into its raw codeword. Writes and injections return status/data zero. Op 3 has no side effects and returns status 3 and zero. Hamming positions 1–38 map to bits 0–37. Powers of two are even parity, remaining positions take data LSB first. Bit 38 gives overall even parity. Zero syndrome and even parity return clean status 0. Odd parity with syndrome 0–38 corrects the overall bit or indicated position and returns corrected data with status 1. Otherwise return zero and status 2. Apply this rule to arbitrary masks. Reads do not repair.

When enabled and its bank has no accepted foreground request, scrub the current address, reporting step, address and pre-repair status. Repair only status 1 and advance modulo 64. Otherwise hold and deassert step. Foreground accesses in the other bank can proceed. Responses reflect acceptance-time state.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover access semantics, code layout and injection, correction and detection, scrub collisions. Protocol groups cover arbitration and deadline (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
