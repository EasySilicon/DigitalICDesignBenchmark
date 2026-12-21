// -----------------------------------------------------------------------------
// Deliberately broken variants of round_robin_stream_arbiter, used ONLY to
// qualify the testbench (each mutant must be detected).  NOT part of the
// deliverable RTL and not listed in rtl/files.f.  Exactly one MUT_* macro is
// defined per compilation.
// -----------------------------------------------------------------------------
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

  logic [IDW-1:0] ptr_q;
  logic           hold_q;
  logic [N-1:0]   req_hi;
  logic           any_hi, any_req;
  logic [IDW-1:0] first_hi, first_lo, search, sel, sel_next;

  always_comb begin
    for (int i = 0; i < N; i++)
`ifdef MUT_FIXED_PRIO
      req_hi[i] = in_valid[i];
`elsif MUT_ORIGIN_OFF_BY_ONE
      req_hi[i] = in_valid[i] && (i > int'(ptr_q));
`else
      req_hi[i] = in_valid[i] && (i >= int'(ptr_q));
`endif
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
`ifdef MUT_NO_WRAP
  assign search  = first_hi;
`else
  assign search  = any_hi ? first_hi : first_lo;
`endif

`ifdef MUT_RESELECT_STALL
  assign sel = search;
`else
  assign sel = hold_q ? ptr_q : search;
`endif

`ifdef MUT_VALID_NOT_HELD
  assign out_valid = hold_q ? in_valid[ptr_q] : any_req;
`elsif MUT_NO_WRAP
  assign out_valid = hold_q | any_hi;
`else
  assign out_valid = hold_q | any_req;
`endif
  assign out_id = sel;
`ifdef MUT_STALL_DATA
  assign out_data = in_data[search];
`else
  assign out_data = in_data[sel];
`endif

  always_comb begin
    for (int i = 0; i < N; i++)
`ifdef MUT_MULTI_READY
      in_ready[i] = out_ready && in_valid[i];
`elsif MUT_READY_NO_GATE
      in_ready[i] = out_valid && (sel == IDW'(i));
`elsif MUT_READY_IDLE
      in_ready[i] = out_ready && (sel == IDW'(i));
`elsif MUT_READY_SEARCH
      in_ready[i] = out_ready && out_valid && (search == IDW'(i));
`else
      in_ready[i] = out_ready && out_valid && (sel == IDW'(i));
`endif
  end

`ifdef MUT_PTR_PLUS_ONE
  assign sel_next = (int'(ptr_q) == N - 1) ? '0 : IDW'(ptr_q + 1'b1);
`elsif MUT_HOLD_WHILE_VALID
  assign sel_next = sel;
`else
  assign sel_next = (int'(sel) == N - 1) ? '0 : IDW'(sel + 1'b1);
`endif

`ifdef MUT_SYNC_RESET
  always_ff @(posedge clk) begin
`else
  always_ff @(posedge clk or negedge rst_n) begin
`endif
    if (!rst_n) begin
      ptr_q  <= '0;
      hold_q <= 1'b0;
`ifdef MUT_EARLY_PTR
    end else if (out_valid) begin
      ptr_q  <= sel_next;          // pointer moves without a handshake
      hold_q <= 1'b0;
`elsif MUT_EARLY_PTR_HELD
    end else if (out_valid) begin
      // output is held correctly, but the origin restarts one too far after
      // a stalled transfer (pointer effectively advanced during the stall)
      ptr_q  <= out_ready ? (hold_q ? IDW'(sel_next + 1'b1) : sel_next) : sel;
      hold_q <= !out_ready;
`elsif MUT_RESELECT_STALL
    end else if (out_valid && out_ready) begin
      ptr_q  <= sel_next;
      hold_q <= 1'b0;
`elsif MUT_PTR_IDLE_ADVANCE
    end else if (out_valid || out_ready) begin
      ptr_q  <= out_valid ? (out_ready ? sel_next : sel) : IDW'(ptr_q + 1'b1);
      hold_q <= out_valid && !out_ready;
`else
    end else if (out_valid) begin
      ptr_q  <= out_ready ? sel_next : sel;
      hold_q <= !out_ready;
`endif
    end
  end
endmodule
