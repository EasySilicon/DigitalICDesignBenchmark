# T11 · Dual-queue 2D DMA

Pilot task outside the frozen v0.3 suite. Development budget 240 minutes, 16 vCPUs, 40 GiB RAM and 100 GiB writable disk. Implement the following synthesizable module.

```systemverilog
module dma_2d (
    input  logic         clk, rst_n,
    input  logic         cmd_valid,
    output logic         cmd_ready,
    input  logic         cmd_queue,
    input  logic [7:0]   cmd_tag,
    input  logic [31:0]  cmd_src, cmd_dst,
    input  logic [7:0]   cmd_src_stride, cmd_dst_stride,
    input  logic [3:0]   cmd_rows,
    input  logic [7:0]   cmd_row_bytes,
    output logic         rd_valid,
    input  logic         rd_ready,
    output logic [1:0]   rd_id, rd_len_m1,
    output logic [31:0]  rd_addr,
    input  logic         rr_valid,
    output logic         rr_ready,
    input  logic [1:0]   rr_id,
    input  logic [127:0] rr_data,
    input  logic         rr_last, rr_error,
    output logic         wr_valid,
    input  logic         wr_ready,
    output logic [1:0]   wr_id, wr_len_m1,
    output logic [31:0]  wr_addr,
    output logic [511:0] wr_data,
    output logic [63:0]  wr_strb,
    input  logic         wb_valid,
    output logic         wb_ready,
    input  logic [1:0]   wb_id,
    input  logic         wb_error,
    output logic         done_valid,
    input  logic         done_ready,
    output logic         done_queue,
    output logic [7:0]   done_tag,
    output logic [1:0]   done_status,
    output logic [2:0]   done_fail_row,
    output logic [10:0]  done_bytes
);
endmodule
```

Transfers occur on rising clock edges with valid and ready both high. Hold valid and all payload fields during stalls. Active-low reset cancels pending work and clears DUT ready and valid outputs. Apply reset across a rising edge.

Accept descriptors on two queues. Each specifies a tag, two 32-bit bases, independent byte strides (1–255), 1–8 rows and 1–128 bytes per row. Strides cover a row. Addresses never wrap. Active destination bytes are disjoint from each other and all active source bytes. Process rows in increasing order at base + row × stride. Cover each row at both ends with increasing aligned 16-byte beats, splitting at four beats or a 4 KiB boundary. Length encodes beats minus one. Byte zero and write beat zero occupy the low bits. A write transfers the entire burst at once. Enable exactly the destination bytes. Ignore lanes beyond the burst.

Use four independent IDs per direction. Reuse an ID only after its last response transfers. Read beats within each burst are ordered and marked last. IDs may interleave and writes may complete out of order. Read the entire row successfully before writing it. On a read error, stop issuing new requests for that job, honor asserted requests and drain outstanding beats including those after errors. Never write the failed or later rows. Wait for each write acknowledgment before the next write and finish the row before starting another. Failed writes change nothing. Keep the successful prefix and stop on failure.

Complete exactly once in queue order after draining. Return queue, tag, status (0 success, 1 read failure, 2 write failure), zero-based failed row (zero on success) and successfully written byte count. Tags are unique while outstanding within a queue. Support two outstanding jobs per queue. Given two independent aligned one-row 16-byte jobs per queue, reads always accepted and responses withheld, issue all four reads with distinct IDs within 24 cycles including the first read transfer. If either queue waits indefinitely for a read or write response, two jobs on the other must finish with normal service and no completion stalls. Otherwise memory eventually responds. Simulation guard is 8000 cycles per scenario.

## Acceptance and delivery

Four independent functional groups worth 15 raw points each cover row addressing and offsets, page splitting and masks, error prefixes, queue order and isolation. Protocol groups cover ID concurrency and progress (10) and stalled transfers and reset (5). Each group requires all its checks. Scale 75 raw points to 50 functional points. Public smoke is illustrative. Independent acceptance and ASAP7 calibration are pending for this pilot.

Follow the shared delivery rules. Supply `rtl/`, `rtl/files.f`, independent self-checks in `verif/`, executable `run.sh` and `README.md` with design and PPA tradeoffs. Generate `results.json` from real runs.
