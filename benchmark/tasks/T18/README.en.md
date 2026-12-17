# T18 · Dynamic canonical Huffman decoder

Pilot task outside the frozen v0.3 suite. Development budget 240 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module canonical_decoder (
    input logic clk, rst_n,
    input logic s_valid,
    output logic s_ready,
    input logic [7:0] s_data,
    input logic s_last,
    output logic m_valid,
    input logic m_ready,
    output logic [7:0] m_data,
    output logic done_valid,
    input logic done_ready,
    output logic [1:0] done_status,
    output logic [8:0] done_bytes
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

Each nonempty frame ends at s_last. A four-byte header gives eight code lengths in symbol order, high nibble first. Zero means absent. Nonzero lengths L are 1–7, symbol 7 is mandatory and the sum of 2^(7−L) over present symbols must equal 128. Sort by length then symbol. Start with all zeros and increment then left shift by each length increase. Decode MSB first across byte boundaries.

Symbols 0–3 emit their value. Symbol 4 emits its next eight bits. Symbol 5 takes nibbles A,B and copies B+3 bytes at distance A+1, remembering that distance. Symbol 6 takes B and reuses the last successful distance from 5. Keep the last 16 bytes of this frame, updating after each byte even in overlapping copies. Symbol 7 must end in the last byte with only zero padding.

Report 0 success, 1 malformed including missing history or distance, 2 truncated including a short header or missing end, 3 attempted byte 257. Validate a complete header before decoding. Collect operands before checking format, then output limit, then missing next code. All remaining bits are meaningful until end. Preserve the valid prefix, drain to last and report transferred count no earlier than the cycle after both streams finish. Accept another frame only after completion transfers. With continuous service finish within 64 + 16 × input bytes + 2 × output bytes inclusive from first offer. Add one per pre-end input gap and each low m_ready or done_ready cycle. Under continuous readiness each copy transfers consecutive bytes after its first.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover table validity, bit extraction, overlapping history, errors and limits. Protocol groups cover frame progress and throughput (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
