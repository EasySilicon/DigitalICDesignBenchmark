// -----------------------------------------------------------------------------
// T06 : AXI4-Lite slave to APB4 master bridge (single clock, async active-low reset)
//
//  * One-deep AW, W and AR request buffers; the buffered payload drives the APB
//    bus directly (no second copy), so each buffer is held until its
//    transaction has been turned into a response.
//  * One response register per direction (B: resp, R: resp + data).
//  * A single APB transfer at a time: IDLE -> SETUP (1 cycle) -> ACCESS (until
//    PREADY).  PREADY/PSLVERR/PRDATA are only looked at in ACCESS.
//  * Round-robin arbitration between a complete write (AW+W buffered, B free)
//    and a read (AR buffered, R free); writes are preferred after reset.
//  * Invalid address (outside 0x0000_0000..0x0000_FFFF or not 4-byte aligned)
//    -> DECERR without APB access.  WSTRB==0 on a valid address -> OKAY without
//    APB access.
//  * All valid/control state is asynchronously reset.  Pure payload storage
//    (address, protection, write data, read data) carries no reset; it is only
//    observable under a valid flag that is reset.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module axi4lite_to_apb4_bridge (
  input  logic        clk,
  input  logic        rst_n,
  // AXI4-Lite write address
  input  logic [31:0] AWADDR,
  input  logic [2:0]  AWPROT,
  input  logic        AWVALID,
  output logic        AWREADY,
  // AXI4-Lite write data
  input  logic [31:0] WDATA,
  input  logic [3:0]  WSTRB,
  input  logic        WVALID,
  output logic        WREADY,
  // AXI4-Lite write response
  output logic [1:0]  BRESP,
  output logic        BVALID,
  input  logic        BREADY,
  // AXI4-Lite read address
  input  logic [31:0] ARADDR,
  input  logic [2:0]  ARPROT,
  input  logic        ARVALID,
  output logic        ARREADY,
  // AXI4-Lite read data
  output logic [31:0] RDATA,
  output logic [1:0]  RRESP,
  output logic        RVALID,
  input  logic        RREADY,
  // APB4 master
  output logic [15:0] PADDR,
  output logic        PSEL,
  output logic        PENABLE,
  output logic        PWRITE,
  output logic [31:0] PWDATA,
  output logic [3:0]  PSTRB,
  output logic [2:0]  PPROT,
  input  logic [31:0] PRDATA,
  input  logic        PREADY,
  input  logic        PSLVERR
);

  // ---------------------------------------------------------------- state ----
  // control state (asynchronously reset)
  logic        aw_v_q, w_v_q, ar_v_q;     // request buffer occupancy
  logic        aw_bad_q, ar_bad_q;        // buffered address is not decodable
  logic [3:0]  w_strb_q;
  logic        psel_q, penable_q, pwrite_q;
  logic        pref_rd_q;                 // 0: prefer write, 1: prefer read
  logic        bvalid_q, rvalid_q;
  logic [1:0]  bresp_q, rresp_q;
  // payload state (no reset, qualified by the flags above)
  logic [13:0] aw_addr_q, ar_addr_q;      // address bits [15:2]
  logic [2:0]  aw_prot_q, ar_prot_q;
  logic [31:0] w_data_q;
  logic [31:0] rdata_q;

  // ------------------------------------------------------- AXI handshakes ----
  // READY is forced low while reset is asserted so that nothing can be
  // accepted during reset; it reflects buffer occupancy otherwise.
  assign AWREADY = rst_n & ~aw_v_q;
  assign WREADY  = rst_n & ~w_v_q;
  assign ARREADY = rst_n & ~ar_v_q;

  logic aw_hs, w_hs, ar_hs;
  assign aw_hs = AWVALID & ~aw_v_q;
  assign w_hs  = WVALID  & ~w_v_q;
  assign ar_hs = ARVALID & ~ar_v_q;

  // ---------------------------------------------------------- arbitration ----
  logic idle, done;
  logic wr_req, rd_req, gnt_w, gnt_r;
  logic w_noapb, start_w, start_r, w_fin, r_fin;

  assign idle    = ~psel_q;
  assign done    = penable_q & PREADY;            // penable_q implies psel_q

  assign wr_req  = aw_v_q & w_v_q & ~bvalid_q;    // complete write, B free
  assign rd_req  = ar_v_q & ~rvalid_q;            // read, R free

  assign gnt_w   = idle & wr_req & ~(rd_req &  pref_rd_q);
  assign gnt_r   = idle & rd_req & ~(wr_req & ~pref_rd_q);

  assign w_noapb = aw_bad_q | ~(|w_strb_q);       // DECERR or zero-strobe write
  assign start_w = gnt_w & ~w_noapb;
  assign start_r = gnt_r & ~ar_bad_q;

  // transaction turns into a response (and frees its request buffers)
  assign w_fin   = (gnt_w & w_noapb)  | (done &  pwrite_q);
  assign r_fin   = (gnt_r & ar_bad_q) | (done & ~pwrite_q);

  // ------------------------------------------------------ control flops ------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      aw_v_q    <= 1'b0;
      w_v_q     <= 1'b0;
      ar_v_q    <= 1'b0;
      aw_bad_q  <= 1'b0;
      ar_bad_q  <= 1'b0;
      w_strb_q  <= 4'b0;
      psel_q    <= 1'b0;
      penable_q <= 1'b0;
      pwrite_q  <= 1'b0;
      pref_rd_q <= 1'b0;
      bvalid_q  <= 1'b0;
      rvalid_q  <= 1'b0;
      bresp_q   <= 2'b00;
      rresp_q   <= 2'b00;
    end else begin
      // request buffers
      aw_v_q <= (aw_v_q | AWVALID) & ~w_fin;
      w_v_q  <= (w_v_q  | WVALID ) & ~w_fin;
      ar_v_q <= (ar_v_q | ARVALID) & ~r_fin;
      if (aw_hs) aw_bad_q <= (|AWADDR[31:16]) | (|AWADDR[1:0]);
      if (ar_hs) ar_bad_q <= (|ARADDR[31:16]) | (|ARADDR[1:0]);
      if (w_hs)  w_strb_q <= WSTRB;

      // APB sequencer
      psel_q    <= idle ? (start_w | start_r) : ~done;
      penable_q <= psel_q & ~done;
      if (idle) pwrite_q <= start_w;

      // round-robin pointer: the direction just served loses priority
      if (gnt_w | gnt_r) pref_rd_q <= gnt_w;

      // response registers
      bvalid_q <= w_fin | (bvalid_q & ~BREADY);
      rvalid_q <= r_fin | (rvalid_q & ~RREADY);
      if (w_fin) bresp_q <= psel_q ? {PSLVERR, 1'b0} : {aw_bad_q, aw_bad_q};
      if (r_fin) rresp_q <= psel_q ? {PSLVERR, 1'b0} : 2'b11;
    end
  end

  // ------------------------------------------------------ payload flops ------
  always_ff @(posedge clk) begin
    if (aw_hs) begin
      aw_addr_q <= AWADDR[15:2];
      aw_prot_q <= AWPROT;
    end
    if (ar_hs) begin
      ar_addr_q <= ARADDR[15:2];
      ar_prot_q <= ARPROT;
    end
    if (w_hs)  w_data_q <= WDATA;
    if (r_fin) rdata_q  <= (psel_q & ~PSLVERR) ? PRDATA : 32'h0;
  end

  // ------------------------------------------------------------- outputs -----
  assign BVALID  = bvalid_q;
  assign BRESP   = bresp_q;
  assign RVALID  = rvalid_q;
  assign RRESP   = rresp_q;
  assign RDATA   = rdata_q;

  assign PSEL    = psel_q;
  assign PENABLE = penable_q;
  assign PWRITE  = pwrite_q;
  // A valid address is 4-byte aligned, so PADDR[1:0] is constant zero.
  assign PADDR   = {pwrite_q ? aw_addr_q : ar_addr_q, 2'b00};
  assign PPROT   = pwrite_q ? aw_prot_q : ar_prot_q;
  // Write data/strobes are gated by the direction flag: zero (and therefore
  // stable) for reads even when a new W beat is buffered during a read.
  assign PWDATA  = w_data_q & {32{pwrite_q}};
  assign PSTRB   = w_strb_q & {4{pwrite_q}};

endmodule
