# T15 · Streaming dictionary decoder

Pilot task outside the frozen v0.3 suite. Development budget 120 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module lz_stream_decoder (
    input  logic        clk, rst_n,
    input  logic        s_valid,
    output logic        s_ready,
    input  logic [7:0]  s_data,
    input  logic        s_last,
    output logic        m_valid,
    input  logic        m_ready,
    output logic [7:0]  m_data,
    output logic        done_valid,
    input  logic        done_ready,
    output logic [1:0]  done_status,
    output logic [10:0] done_bytes
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

A frame starts with empty history and ends at s_last. Hex 00–3F copies the next low-six-bits + 1 literal bytes. 40–7F takes a distance byte and copies low-six-bits + 3 bytes. 80–BF repeats its operand that many times. C0 must be the final byte. Higher codes are illegal. Distance is 1–64 and cannot exceed history length. Update history byte by byte including overlapping copies and read the oldest byte before overwriting it.

Deliver the valid prefix up to 1024 bytes, including available partial literals and operations completed on the last input byte. Report status 0 success, 1 malformed (including bad distance or early C0), 2 truncated (including missing C0), 3 attempted byte 1025. Format or overflow precedes truncation at the same point. Stop generating on error and drain through last. Report transferred byte count only after input and output finish. Start the next frame after completion transfers. With output always ready below the limit, transfer the first copied or repeated byte within eight cycles of accepting the operand and the rest on consecutive cycles.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover literals and repeats, overlap and wrap, malformed and truncated streams, output limit and count. Protocol groups cover copy throughput (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
