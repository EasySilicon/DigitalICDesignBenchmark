# T13 · Four-port multicast switch

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module multicast_switch (
    input  logic             clk, rst_n,
    input  logic [3:0]       in_valid,
    output logic [3:0]       in_ready,
    input  logic [3:0][31:0] in_data,
    input  logic [3:0]       in_last,
    input  logic [3:0][3:0]  in_dest,
    output logic [3:0]       out_valid,
    input  logic [3:0]       out_ready,
    output logic [3:0][31:0] out_data,
    output logic [3:0]       out_last,
    output logic [3:0][1:0]  out_source
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

Each of four independent inputs supplies 1–4 words per packet. The first accepted word selects a nonempty destination bitmap. Ignore subsequent destination fields. Last marks the final word. Accept two complete packets per input even while one awaits delivery. Only complete packets can transmit. Send exactly one copy per selected output with source ID on every word and last on its final word. Keep packets contiguous per output. Preserve per-source order separately at each destination. Unrelated destinations and already served destinations need not wait for a blocked copy.

If input zero sends first to blocked output zero then to ready output one, the latter must finish before zero resumes (at least 50 cycles of service). At a continuously ready output a continuously eligible source may be bypassed by at most three packets. Eligibility requires a complete pending packet with no older obligation to this output. Arbitration between sources is otherwise free. Reset cancels partial and queued packets.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover routing and source, packet boundaries, two-slot ordering, exact replication. Protocol groups cover isolation and fairness (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
