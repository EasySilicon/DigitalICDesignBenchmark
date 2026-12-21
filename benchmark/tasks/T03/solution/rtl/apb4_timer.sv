`timescale 1ns/1ps
// -----------------------------------------------------------------------------
// apb4_timer : 32-bit APB4 down-counting timer with interrupt (benchmark T03)
//
//   0x000 CTRL   [0] enable  [1] auto_reload  [2] irq_enable   (others RAZ/WI)
//   0x004 LOAD   32-bit reload value
//   0x008 COUNT  32-bit current count (software may preload)
//   0x00C STATUS [0] pending (write 1 with PSTRB[0] to clear)
//
// * No wait states: PREADY = PSEL & PENABLE.
// * PSLVERR only in the access phase, for unaligned / unmapped addresses.
// * Timer events are computed from the pre-edge state; an APB write with a
//   non-zero strobe to the same register (CTRL / COUNT) or a STATUS W1C
//   overrides the timer update of that register on the same edge.
// * rst_n is asynchronous, active low and clears all 68 state bits.
//
// The code is written in the Verilog-2005 subset of SystemVerilog so that it
// is accepted unchanged by Verilator, Icarus, Yosys and commercial tools.
// -----------------------------------------------------------------------------
module apb4_timer (
  input  wire        clk,
  input  wire        rst_n,
  input  wire        PSEL,
  input  wire        PENABLE,
  input  wire        PWRITE,
  input  wire [11:0] PADDR,
  input  wire [31:0] PWDATA,
  input  wire [3:0]  PSTRB,
  input  wire [2:0]  PPROT,     // no permission check: intentionally unused
  output wire [31:0] PRDATA,
  output wire        PREADY,
  output wire        PSLVERR,
  output wire        irq
);

  // ---------------------------------------------------------------- state --
  reg        en_q;      // CTRL[0]
  reg        ar_q;      // CTRL[1]
  reg        ie_q;      // CTRL[2]
  reg        pend_q;    // STATUS[0]
  reg [31:0] load_q;
  reg [31:0] count_q;

  // --------------------------------------------------------------- decode --
  wire access  = PSEL & PENABLE;
  wire addr_ok = ~(|PADDR[11:4]) & ~(|PADDR[1:0]);
  wire hit     = access & addr_ok;
  wire wr      = hit & PWRITE;
  wire rd      = hit & ~PWRITE;

  wire a_ctrl  = ~PADDR[3] & ~PADDR[2];
  wire a_load  = ~PADDR[3] &  PADDR[2];
  wire a_count =  PADDR[3] & ~PADDR[2];
  wire a_stat  =  PADDR[3] &  PADDR[2];

  wire strb_any = |PSTRB;

  wire       wr_ctrl_b0  = wr & a_ctrl & PSTRB[0];
  wire       wr_ctrl_any = wr & a_ctrl & strb_any;
  wire       wr_load     = wr & a_load;
  wire       wr_count    = wr & a_count;
  wire       wr_cnt_any  = wr_count & strb_any;
  wire [3:0] wr_load_b   = {4{wr_load}}  & PSTRB;
  wire [3:0] wr_cnt_b    = {4{wr_count}} & PSTRB;
  wire       clr_pend    = wr & a_stat & PSTRB[0] & PWDATA[0];

  assign PREADY  = access;
  assign PSLVERR = access & ~addr_ok;

  // ---------------------------------------------------------------- timer --
  // Zero detection per nibble; shared by the terminal detector and by the
  // decrementer's borrow network.
  wire [7:0] nz;                       // nz[k] : nibble k of COUNT is zero
  genvar k;
  generate
    for (k = 0; k < 8; k = k + 1) begin : g_nz
      assign nz[k] = ~(|count_q[4*k +: 4]);
    end
  endgenerate

  wire z_lo  = &nz[3:0];
  wire z_hi  = &nz[7:4];
  wire zero  = z_lo & z_hi;
  wire term  = en_q & zero;            // terminal event (pre-edge state)

  // Decrement is active when enabled, COUNT != 0 and COUNT is not written
  // with a non-zero strobe on this edge.  Reload likewise.
  wire dec    = en_q & ~zero & ~wr_cnt_any;
  wire reload = term & ar_q & ~wr_cnt_any;

  // Toggle vector of "COUNT - 1": bit i toggles when all lower bits are zero.
  // Borrow enters nibble k through bw[k]; two-level look-ahead (nibble/half).
  wire [7:0]  bw;
  wire [31:0] tgl;
  assign bw[0] = dec;
  assign bw[1] = bw[0] & nz[0];
  assign bw[2] = bw[1] & nz[1];
  assign bw[3] = bw[2] & nz[2];
  assign bw[4] = dec   & z_lo;
  assign bw[5] = bw[4] & nz[4];
  assign bw[6] = bw[5] & nz[5];
  assign bw[7] = bw[6] & nz[6];
  generate
    for (k = 0; k < 8; k = k + 1) begin : g_tgl
      assign tgl[4*k+0] = bw[k];
      assign tgl[4*k+1] = bw[k] & ~count_q[4*k];
      assign tgl[4*k+2] = bw[k] & ~(count_q[4*k] | count_q[4*k+1]);
      assign tgl[4*k+3] = bw[k] & ~(count_q[4*k] | count_q[4*k+1] | count_q[4*k+2]);
    end
  endgenerate

  // When "reload" is set COUNT is zero and tgl is zero, so OR-ing is enough.
  // When COUNT is written, dec/reload are 0 and unstrobed bytes hold.
  wire [31:0] count_tmr = (count_q ^ tgl) | ({32{reload}} & load_q);
  wire [31:0] count_d;
  wire [31:0] load_d;
  generate
    for (k = 0; k < 4; k = k + 1) begin : g_byte
      assign count_d[8*k +: 8] = wr_cnt_b[k]  ? PWDATA[8*k +: 8] : count_tmr[8*k +: 8];
      assign load_d [8*k +: 8] = wr_load_b[k] ? PWDATA[8*k +: 8] : load_q   [8*k +: 8];
    end
  endgenerate

  // CTRL: a non-zero-strobe CTRL write overrides the terminal auto-disable.
  wire en_d = wr_ctrl_b0 ? PWDATA[0] : (en_q & (~zero | ar_q | wr_ctrl_any));
  wire ar_d = wr_ctrl_b0 ? PWDATA[1] : ar_q;
  wire ie_d = wr_ctrl_b0 ? PWDATA[2] : ie_q;

  // STATUS: W1C wins over a same-edge terminal event.
  wire pend_d = ~clr_pend & (pend_q | term);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      en_q    <= 1'b0;
      ar_q    <= 1'b0;
      ie_q    <= 1'b0;
      pend_q  <= 1'b0;
      load_q  <= 32'd0;
      count_q <= 32'd0;
    end else begin
      en_q    <= en_d;
      ar_q    <= ar_d;
      ie_q    <= ie_d;
      pend_q  <= pend_d;
      load_q  <= load_d;
      count_q <= count_d;
    end
  end

  // ----------------------------------------------------------------- read --
  // PRDATA is driven only during a valid read access and is zero otherwise
  // (invalid reads return zero; the idle bus sees no COUNT toggling).
  wire r_ctrl  = rd & a_ctrl;
  wire r_load  = rd & a_load;
  wire r_count = rd & a_count;
  wire r_stat  = rd & a_stat;

  assign PRDATA[31:3] = ({29{r_load}} & load_q[31:3]) | ({29{r_count}} & count_q[31:3]);
  assign PRDATA[2:1]  = ({2{r_load}} & load_q[2:1]) | ({2{r_count}} & count_q[2:1]) |
                        ({2{r_ctrl}} & {ie_q, ar_q});
  assign PRDATA[0]    = (r_load & load_q[0]) | (r_count & count_q[0]) |
                        (r_ctrl & en_q) | (r_stat & pend_q);

  assign irq = pend_q & ie_q;

  // PPROT is accepted but ignored by specification.
  wire unused_pprot = &{1'b0, PPROT};

endmodule
