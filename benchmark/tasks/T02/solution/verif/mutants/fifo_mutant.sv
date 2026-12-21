// -----------------------------------------------------------------------------
// Deliberately broken FIFOs used ONLY to prove that verif/tb_fifo.sv detects
// bugs (mutation check). Not part of the design; never listed in rtl/files.f.
// Select the bug at run time with the plusarg +MUTANT=<n> (0 = correct FIFO):
//   1 full FIFO refuses a write even when a read succeeds in the same cycle
//   2 undersized occupancy: capacity is DEPTH-1
//   3 pointers wrap at a power of two instead of at DEPTH
//   4 full FIFO accepts a write and overwrites the stalled head
//   5 empty FIFO falls through (out_valid in the same cycle as the write)
//   6 reset is synchronous instead of asynchronous
//   7 one entry too many is accepted (capacity DEPTH+1 bookkeeping)
//   8 reset does not rewind occupancy (stale data after reset)
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module synchronous_fifo #(
  parameter int WIDTH = 8,
  parameter int DEPTH = 8
) (
  input  logic             clk,
  input  logic             rst_n,
  input  logic             in_valid,
  output logic             in_ready,
  input  logic [WIDTH-1:0] in_data,
  output logic             out_valid,
  input  logic             out_ready,
  output logic [WIDTH-1:0] out_data
);
  localparam int AW  = $clog2(DEPTH);
  int M = 0;                                    // selected bug
  initial void'($value$plusargs("MUTANT=%d", M));
  int CAP, MOD;
  assign CAP = (M == 2) ? DEPTH - 1 : (M == 7) ? DEPTH + 1 : DEPTH;
  assign MOD = (M == 3) ? (1 << AW) : DEPTH;

  logic [WIDTH-1:0] mem [0:DEPTH-1];        // exactly DEPTH entries
  logic [AW:0]      wr_ptr, rd_ptr;
  logic [AW+1:0]    count;
  logic             full, empty, push, pop;

  assign full      = (int'(count) >= CAP);
  assign empty     = (count == '0);
  assign in_ready  = (M == 1) ? !full : (M == 4) ? 1'b1 : (!full || out_ready);
  assign out_valid = (M == 5) ? (!empty || in_valid) : !empty;
  assign out_data  = (M == 5 && empty) ? in_data :
                     (int'(rd_ptr) < DEPTH) ? mem[rd_ptr[AW-1:0]] : '0;  // out-of-range slot does not exist
  assign push      = in_valid && in_ready;
  assign pop       = out_valid && out_ready;

  task automatic step();
    if (push && !(M == 5 && empty && pop)) begin
      if (M == 4 && full && !pop) begin
        mem[rd_ptr[AW-1:0]] <= in_data;       // clobber the stalled head
      end else begin
        if (int'(wr_ptr) < DEPTH) mem[wr_ptr[AW-1:0]] <= in_data;
        wr_ptr <= (int'(wr_ptr) == MOD - 1) ? '0 : wr_ptr + 1'b1;
      end
    end
    if (pop && !(M == 5 && empty))
      rd_ptr <= (int'(rd_ptr) == MOD - 1) ? '0 : rd_ptr + 1'b1;
    if (M == 5 && empty) begin
      if (push && !pop) count <= count + 1'b1;
    end else if (M == 4 && full && push && !pop) begin
      count <= count;
    end else if (push && !pop) count <= count + 1'b1;
    else if (pop && !push)     count <= count - 1'b1;
  endtask

  logic arst_n;                                 // mutant 6 ignores the async path
  assign arst_n = rst_n | (M == 6);

  always_ff @(posedge clk or negedge arst_n) begin
    if (!arst_n) begin
      wr_ptr <= '0; rd_ptr <= '0;
      count  <= (M == 8 && count > 1) ? (AW+2)'(1) : '0;
    end else if (M == 6 && !rst_n) begin
      wr_ptr <= '0; rd_ptr <= '0; count <= '0;
    end else step();
  end
endmodule
