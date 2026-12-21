// SerDes RX comma aligner (benchmark task T01).
//
// 10-bit slices arrive LSB first.  A 9-bit history plus the current slice
// forms a 19-bit vector v; the 10-bit window ending at slice bit j is
// v[j+9:j] (bit 0 earliest).  While unlocked all ten windows are compared
// against both commas and a single (phase, count) chain tracks commas that
// are exactly 10 bits apart.  While locked the window at the locked phase is
// the reconstructed symbol and the same counter counts symbols in a frame.
module serdes_rx_comma_aligner (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       rx_valid,
  input  logic [9:0] rx_bits,
  output logic       locked,
  output logic       symbol_valid,
  output logic [9:0] symbol_out
);
  localparam logic [9:0] COMMA_P = 10'b0011111010;  // COMMA_N is its complement

  logic [8:0] hist;     // last 9 accepted bits, hist[8] most recent
  logic       hist_ok;  // hist holds real bits (a slice was accepted since reset)
  logic [3:0] ph;       // slice bit index at which a comma/symbol ends
  logic [3:0] cnt;      // unlocked: commas in chain (0..2); locked: symbol index
  logic       miss;     // previous expected marker was not a comma

  logic [18:0] v;
  logic [9:0]  det;     // comma ends at slice bit j
  logic [9:0]  sym_nxt; // window ending at slice bit ph
  logic        det_ph;

  assign v       = {rx_bits, hist};
  assign sym_nxt = 10'(v >> ph);

  // COMMA_N == ~COMMA_P, so a window is a comma of either polarity exactly
  // when its nine adjacent-bit transitions equal those of COMMA_P.  The
  // transition vector of v is shared by all ten windows.
  localparam logic [8:0] COMMA_T = COMMA_P[9:1] ^ COMMA_P[8:0];
  logic [17:0] tr;
  assign tr = v[18:1] ^ v[17:0];

  always_comb begin
    for (int j = 0; j < 10; j++) begin
      det[j] = (tr[j+:9] == COMMA_T);
      if (j != 9 && !hist_ok) det[j] = 1'b0;
    end
  end

  assign det_ph = det[ph];

  // On the loss-of-lock slice only windows ending after the failed marker
  // may start a new chain.
  logic [9:0] dsel;
  logic [3:0] q;
  logic       any;
  always_comb begin
    for (int j = 0; j < 10; j++)
      dsel[j] = det[j] && (!locked || (4'(j) > ph));
    // Distinct commas can only end 9 bits apart inside one slice (bits 0 and
    // 9); the OR-encoder then yields 9, the only chain that can still grow.
    q[0] = dsel[1] | dsel[3] | dsel[5] | dsel[7] | dsel[9];
    q[1] = dsel[2] | dsel[3] | dsel[6] | dsel[7];
    q[2] = dsel[4] | dsel[5] | dsel[6] | dsel[7];
    q[3] = dsel[8] | dsel[9];
    any  = |dsel;
  end

  logic marker, lose, lock_now;
  assign marker   = &cnt;
  assign lose     = locked && marker && miss && !det_ph;
  assign lock_now = !locked && cnt[1] && det_ph;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      locked       <= 1'b0;
      symbol_valid <= 1'b0;
      hist         <= '0;
      hist_ok      <= 1'b0;
      ph           <= '0;
      cnt          <= '0;
      miss         <= 1'b0;
    end else begin
      symbol_valid <= rx_valid && locked && !lose;
      if (rx_valid) begin
        hist    <= rx_bits[9:1];
        hist_ok <= 1'b1;
        if (locked && !lose) begin
          cnt <= cnt + 4'd1;
          if (marker) miss <= !det_ph;
        end else if (lock_now) begin
          locked <= 1'b1;
          cnt    <= '0;
          miss   <= 1'b0;
        end else begin
          locked <= 1'b0;
          if (any) ph <= q;
          cnt <= {2'b00, any && !locked && (q == ph) && cnt[0],
                         any && !(!locked && (q == ph) && cnt[0])};
        end
      end
    end
  end

  // Payload register: no reset needed, only observable when symbol_valid.
  always_ff @(posedge clk) begin
    if (rx_valid && locked) symbol_out <= sym_nxt;
  end
endmodule
