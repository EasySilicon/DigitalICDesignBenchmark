// -----------------------------------------------------------------------------
// synchronous_fifo : parameterized single-clock ready/valid FIFO (task T02)
//
//  * Capacity is exactly DEPTH entries (any DEPTH >= 2, power of two or not).
//  * Storage is exactly DEPTH x WIDTH payload flops (no reset, enable only)
//    plus two binary pointers and two status flags (asynchronous reset).
//  * No fall-through: out_valid comes straight from a flop, so an item written
//    into an empty FIFO is visible no earlier than the following cycle.
//  * A full FIFO accepts a write in the same cycle as a successful read
//    (in_ready = ~full | out_ready; a full FIFO always has out_valid = 1).
//  * out_data is a pure function of the read pointer and the payload flops,
//    hence it is held while the output is stalled.
//  * rst_n is asynchronous, active low. Only the control state is reset; stale
//    payload is unobservable because out_valid is low while empty.
//
// Written in plain Verilog-2005 syntax (no SystemVerilog-only constructs, flat
// vectors) so that all common frontends accept it: Yosys with or without -sv,
// yosys-slang, Icarus and the Verilator simulator.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module synchronous_fifo #(
  parameter integer WIDTH = 8,
  parameter integer DEPTH = 3
) (
  input  wire             clk,
  input  wire             rst_n,
  input  wire             in_valid,
  output wire             in_ready,
  input  wire [WIDTH-1:0] in_data,
  output wire             out_valid,
  input  wire             out_ready,
  output wire [WIDTH-1:0] out_data
);

  localparam integer AW = (DEPTH > 2) ? $clog2(DEPTH) : 1;  // pointer width
  localparam integer P  = 1 << AW;                          // read-mux leaves
  localparam integer LAST_I = DEPTH - 1;
  localparam [AW-1:0] LAST = LAST_I[AW-1:0];            // highest pointer value
  localparam [AW-1:0] ONE  = {{(AW-1){1'b0}}, 1'b1};

  // ---------------------------------------------------------------------------
  // Control state
  // ---------------------------------------------------------------------------
  reg  [AW-1:0] wr_ptr_q, rd_ptr_q;
  wire [AW-1:0] wr_ptr_n, rd_ptr_n;
  reg           full_q;       // occupancy == DEPTH
  reg           valid_q;      // occupancy != 0
  wire          push, pop;

  assign out_valid = valid_q;
  assign in_ready  = ~full_q | out_ready;
  assign push      = in_valid & in_ready;
  assign pop       = valid_q & out_ready;

  // Pointer increment. For a power-of-two DEPTH the binary counter wraps by
  // itself. Otherwise the pointer returns to 0 after DEPTH-1; because pointers
  // only ever hold 0..DEPTH-1, "pointer == DEPTH-1" is equivalent to "every
  // bit that is set in DEPTH-1 is also set in the pointer" (cheaper compare).
  generate
    if (DEPTH == P) begin : g_wrap_pow2
      assign wr_ptr_n = wr_ptr_q + ONE;
      assign rd_ptr_n = rd_ptr_q + ONE;
    end else begin : g_wrap_any
      assign wr_ptr_n = ((wr_ptr_q & LAST) == LAST) ? {AW{1'b0}} : (wr_ptr_q + ONE);
      assign rd_ptr_n = ((rd_ptr_q & LAST) == LAST) ? {AW{1'b0}} : (rd_ptr_q + ONE);
    end
  endgenerate

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wr_ptr_q <= {AW{1'b0}};
      rd_ptr_q <= {AW{1'b0}};
      full_q   <= 1'b0;
      valid_q  <= 1'b0;
    end else begin
      if (push) wr_ptr_q <= wr_ptr_n;
      if (pop)  rd_ptr_q <= rd_ptr_n;
      if (push != pop) begin
        // push only: full when the write pointer catches the read pointer.
        // pop only : empty when the read pointer catches the write pointer.
        full_q  <= push & (wr_ptr_n == rd_ptr_q);
        valid_q <= push | (rd_ptr_n != wr_ptr_q);
      end
    end
  end

  // ---------------------------------------------------------------------------
  // Payload storage: DEPTH x WIDTH enable flops, no reset
  // ---------------------------------------------------------------------------
  reg  [DEPTH*WIDTH-1:0] mem_q;
  wire [DEPTH-1:0]       wr_en;

  genvar g;
  generate
    for (g = 0; g < DEPTH; g = g + 1) begin : g_mem
      assign wr_en[g] = push & (wr_ptr_q == g);
      always @(posedge clk) begin
        if (wr_en[g]) mem_q[g*WIDTH +: WIDTH] <= in_data;
      end
    end
  endgenerate

  // ---------------------------------------------------------------------------
  // Read multiplexer: explicit binary tree in heap order (node 1 is the root,
  // nodes P..2P-1 are the leaves; node k is stored in slot k-1). Tree level L (root = level 0) is steered by
  // read-pointer bit L, i.e. the LSB - the bit that toggles on every pop -
  // drives only the single root mux per data bit, while the slowly changing
  // high bits drive the wide leaf levels. This keeps the switching activity
  // inside the tree low. Leaf j therefore holds entry bit_reverse(j).
  // Unreachable entries (index >= DEPTH, non-power-of-two DEPTH only) are
  // aliased onto the entry with the MSB cleared, which is the sibling sharing
  // all lower pointer bits, so the corresponding mux collapses in synthesis.
  // ---------------------------------------------------------------------------
  function automatic integer leaf_entry(input integer j);
    integer b, e;
    begin
      e = 0;
      for (b = 0; b < AW; b = b + 1) begin
        if (((j >> b) & 1) != 0) e = e + (1 << (AW - 1 - b));
      end
      if (e >= DEPTH) e = e - (P / 2);
      leaf_entry = e;
    end
  endfunction

  wire [(2*P-1)*WIDTH-1:0] node;

  generate
    for (g = 0; g < P; g = g + 1) begin : g_leaf
      assign node[(P+g-1)*WIDTH +: WIDTH] = mem_q[leaf_entry(g)*WIDTH +: WIDTH];
    end
    for (g = 1; g < P; g = g + 1) begin : g_node
      // node g is on tree level $clog2(g+1)-1
      assign node[(g-1)*WIDTH +: WIDTH] = rd_ptr_q[$clog2(g + 1) - 1]
                                          ? node[(2*g)*WIDTH +: WIDTH]
                                          : node[(2*g-1)*WIDTH +: WIDTH];
    end
  endgenerate
  assign out_data = node[0 +: WIDTH];

endmodule
