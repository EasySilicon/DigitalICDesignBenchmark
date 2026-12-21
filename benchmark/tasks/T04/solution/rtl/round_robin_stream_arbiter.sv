// -----------------------------------------------------------------------------
// round_robin_stream_arbiter
//
// Per-transaction ready/valid round-robin arbiter (benchmark task T04).
//
//   * Combinational request -> grant -> data path (no throughput buffer, no
//     per-input storage): with no stalls one request is accepted every cycle.
//   * State is exactly one arbitration pointer `ptr_q` plus one
//     stalled-selection flag `hold_q` ($clog2(N)+1 flip-flops in total):
//       hold_q == 0 : ptr_q is the circular search origin.
//       hold_q == 1 : ptr_q is the ID of the selection that was presented
//                     with out_valid && !out_ready at the last rising edge.
//                     ID, data-mux select and valid are held until the output
//                     handshake; later requests cannot preempt it.
//     While a selection is stalled the old search origin is dead state (the
//     next origin is always "held ID + 1"), so both share one register.  Seen
//     from the ports, the search origin only ever moves on an output
//     handshake.
//   * rst_n is asynchronous, active low: it immediately clears the search
//     origin to zero and cancels a stalled selection.  The combinational
//     outputs are not gated by rst_n.
//   * out_data / out_id are don't-care while out_valid is low (they show
//     source 0); in_ready is all-zero whenever out_valid or out_ready is low.
//
// Verified for N = 4, 8 and WIDTH = 8, 32.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module round_robin_stream_arbiter #(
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

  logic [IDW-1:0] ptr_q;    // search origin, or the held ID while hold_q is set
  logic           hold_q;   // a stalled selection must be held

  // ---------------------------------------------------------------------------
  // Circular search.
  //   req_hi : requests at or above the pointer.  While a selection is held,
  //            every position at or above the pointer is forced, so the lowest
  //            set bit of req_hi is the held ID itself (ptr_q) no matter what
  //            the request inputs do.
  //   first_hi / first_lo : lowest set index of req_hi / of all requests
  //            (the wrap-around candidate).
  // ---------------------------------------------------------------------------
  logic [N-1:0]   req_hi;
  logic           any_hi;
  logic [IDW-1:0] first_hi;
  logic [IDW-1:0] first_lo;
  logic [IDW-1:0] sel;

  always_comb begin
    for (int i = 0; i < N; i++)
      req_hi[i] = (in_valid[i] || hold_q) && (i >= int'(ptr_q));
  end

  always_comb begin
    first_hi = '0;
    first_lo = '0;
    for (int i = N - 1; i >= 0; i--) begin
      if (req_hi[i])   first_hi = IDW'(i);
      if (in_valid[i]) first_lo = IDW'(i);
    end
  end

  assign any_hi = |req_hi;
  assign sel    = any_hi ? first_hi : first_lo;

  // ---------------------------------------------------------------------------
  // Outputs.  The data path is a one-hot AND-OR multiplexer driven by the
  // decoded select; only in_ready needs the valid/ready qualification.
  // ---------------------------------------------------------------------------
  logic [N-1:0] sel_1h;
  logic         fire;

  always_comb begin
    for (int i = 0; i < N; i++)
      sel_1h[i] = (sel == IDW'(i));
  end

  assign out_valid = hold_q | (|in_valid);
  assign out_id    = sel;
  assign fire      = out_valid & out_ready;
  assign in_ready  = sel_1h & {N{fire}};

  always_comb begin
    out_data = '0;
    for (int i = 0; i < N; i++)
      out_data |= in_data[i] & {WIDTH{sel_1h[i]}};
  end

  // ---------------------------------------------------------------------------
  // State.  Handshake: pointer <- served ID + 1 (mod N), hold cleared.
  //         Stall    : pointer <- selected ID, hold set.
  //         Idle     : nothing changes.
  // ---------------------------------------------------------------------------
  logic [IDW-1:0] ptr_d;

  always_comb begin
    if (!out_ready)                    ptr_d = sel;
    else if (int'(sel) == N - 1)       ptr_d = '0;
    else                               ptr_d = IDW'(sel + 1'b1);
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      ptr_q  <= '0;
      hold_q <= 1'b0;
    end else begin
      if (out_valid) ptr_q <= ptr_d;
      hold_q <= out_valid & ~out_ready;
    end
  end

endmodule
