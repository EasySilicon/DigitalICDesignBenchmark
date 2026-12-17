# T19 · Out-of-order packet reassembly with CRC

Pilot task outside the frozen v0.3 suite. Development budget 240 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module packet_reassembly (
    input logic clk, rst_n, tick,
    input logic s_valid,
    output logic s_ready,
    input logic [1:0] s_id,
    input logic [3:0] s_tag,
    input logic s_open,
    input logic [7:0] s_seq,
    input logic [31:0] s_data,
    input logic [3:0] s_keep,
    input logic s_end,
    output logic m_valid,
    input logic m_ready,
    output logic [1:0] m_id,
    output logic [3:0] m_tag,
    output logic [1:0] m_status,
    output logic [15:0] m_data,
    output logic [1:0] m_keep,
    output logic m_last,
    output logic [7:0] m_crc
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Assertion is asynchronous.

Four IDs start idle. Open an idle ID with tag and base sequence. Otherwise an open stalls. Fragments are always ready. These ready rules apply even when invalid. Ignore fragments outside collection or with stale tag. A reused tag cannot alias a previous instance. Each enabled lane i gives byte i at (seq+i−base) modulo 256. End declares length one past the highest enabled position. Allow sparse, duplicate and overlapping fragments.

Seal as status 1 for empty mask, position above 15, inconsistent lengths or any stored/new byte outside declared length. Next priority is status 2 for conflicting bytes. Otherwise merge and seal status 0 once declared length is complete. A new position or first length declaration clears the timer. Otherwise the eighth tick while collecting seals status 3. Opening does not count. Completion and errors take priority over timeout.

Present a valid output exactly when some ID was sealed at cycle start. Round-robin from zero, lock through the last transfer including stalls and resume at the next ID. No bubbles between available packets. Reuse an ID only the cycle after retirement. Return ID, tag and status. Errors send one last beat with zero keep, data and CRC. Success sends low byte first in pairs, keep 3 except an odd tail with keep 1 and zero high byte. Return cumulative CRC through this beat, advancing only on transfer. Start at zero, XOR each byte then shift left eight times, XOR 0x07 when the prior MSB was set, retaining eight bits. No reflection or final XOR.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover wrap and sparse fragments, conflict priority, timeout and stale tags, byte order and CRC. Protocol groups cover locking and scheduling (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
