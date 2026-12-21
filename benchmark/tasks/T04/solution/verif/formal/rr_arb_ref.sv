// -----------------------------------------------------------------------------
// rr_arb_ref - plain "textbook" formulation of the T04 arbiter (binary select,
// explicit hold multiplexer, indexed data mux).  Used only as the golden side
// of the Yosys equivalence proof in verif/formal/; NOT part of the deliverable
// RTL and not listed in rtl/files.f.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module rr_arb_ref #(
  parameter int N     = 4,
  parameter int WIDTH = 8
) (
  input  logic                        clk,
  input  logic                        rst_n,
  input  logic [N-1:0]                in_valid,
  output logic [N-1:0]                in_ready,
  input  logic [N-1:0][WIDTH-1:0]     in_data,
  output logic                        out_valid,
  input  logic                        out_ready,
  output logic [WIDTH-1:0]            out_data,
  output logic [$clog2(N)-1:0]        out_id
);

  localparam int IDW = $clog2(N);

  logic [IDW-1:0] ptr_q;    // search origin, or held ID when hold_q is set
  logic           hold_q;   // a selection is stalled and must be held

  // ---------------------------------------------------------------------------
  // Circular search: first valid source at or above the pointer, otherwise the
  // first valid source from zero (wrap-around).
  // ---------------------------------------------------------------------------
  logic [N-1:0]   req_hi;
  logic           any_hi;
  logic           any_req;
  logic [IDW-1:0] first_hi;
  logic [IDW-1:0] first_lo;
  logic [IDW-1:0] sel;

  always_comb begin
    for (int i = 0; i < N; i++)
      req_hi[i] = in_valid[i] && (i >= int'(ptr_q));
  end

  always_comb begin
    first_hi = '0;
    first_lo = '0;
    for (int i = N - 1; i >= 0; i--) begin
      if (req_hi[i])   first_hi = IDW'(i);
      if (in_valid[i]) first_lo = IDW'(i);
    end
  end

  assign any_hi  = |req_hi;
  assign any_req = |in_valid;

  assign sel = hold_q ? ptr_q : (any_hi ? first_hi : first_lo);

  // ---------------------------------------------------------------------------
  // Outputs
  // ---------------------------------------------------------------------------
  assign out_valid = hold_q | any_req;
  assign out_id    = sel;
  assign out_data  = in_data[sel];

  always_comb begin
    for (int i = 0; i < N; i++)
      in_ready[i] = out_ready && out_valid && (sel == IDW'(i));
  end

  // ---------------------------------------------------------------------------
  // State: advance past the served ID on a handshake, otherwise remember the
  // stalled selection.  Nothing changes while the output is idle.
  // ---------------------------------------------------------------------------
  logic [IDW-1:0] sel_next;
  assign sel_next = (int'(sel) == N - 1) ? '0 : IDW'(sel + 1'b1);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      ptr_q  <= '0;
      hold_q <= 1'b0;
    end else if (out_valid) begin
      ptr_q  <= out_ready ? sel_next : sel;
      hold_q <= !out_ready;
    end
  end

endmodule
