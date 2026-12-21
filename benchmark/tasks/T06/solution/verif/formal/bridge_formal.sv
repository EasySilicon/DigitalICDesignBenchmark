// Formal harness for axi4lite_to_apb4_bridge (SymbiYosys, see bridge.sby).
// Inputs are unconstrained except for the environment rules of the task:
//  * the AXI master keeps VALID and payload stable until the handshake,
//  * reset is applied in the first cycle (asynchronous behaviour itself is
//    covered by simulation; the solver sees the reset as an initial state).
// One-deep shadow copies of the accepted requests predict every APB transfer
// and every response.
module bridge_formal (
  input logic        clk,
  input logic [31:0] AWADDR, input logic [2:0] AWPROT, input logic AWVALID,
  input logic [31:0] WDATA,  input logic [3:0] WSTRB,  input logic WVALID,
  input logic        BREADY,
  input logic [31:0] ARADDR, input logic [2:0] ARPROT, input logic ARVALID,
  input logic        RREADY,
  input logic [31:0] PRDATA, input logic PREADY, input logic PSLVERR
);
  logic        rst_n;
  logic        AWREADY, WREADY, BVALID, ARREADY, RVALID;
  logic [1:0]  BRESP, RRESP;
  logic [31:0] RDATA, PWDATA;
  logic [15:0] PADDR;
  logic        PSEL, PENABLE, PWRITE;
  logic [3:0]  PSTRB;
  logic [2:0]  PPROT;

  // Observation ports added by run_formal.sh to a copy of the RTL (the logic
  // is untouched); they are only used to strengthen the induction.
  logic [13:0] fv_aw_addr, fv_ar_addr;
  logic [2:0]  fv_aw_prot, fv_ar_prot;
  logic        fv_aw_bad, fv_ar_bad;
  logic [31:0] fv_w_data;
  logic [3:0]  fv_w_strb;

  axi4lite_to_apb4_bridge dut (.*);

  logic init = 1'b1;
  always_ff @(posedge clk) init <= 1'b0;
  assign rst_n = ~init;

  function automatic logic addr_ok(input logic [31:0] a);
    addr_ok = (a[31:16] == 16'h0) && (a[1:0] == 2'b00);
  endfunction

  // ---- shadow request copies (cleared when the response becomes visible) ----
  logic        s_aw_v = 0, s_w_v = 0, s_ar_v = 0;
  logic [31:0] s_aw_addr, s_w_data, s_ar_addr;
  logic [2:0]  s_aw_prot, s_ar_prot;
  logic [3:0]  s_w_strb;
  // previous-cycle samples
  logic        p_valid = 0;
  logic        p_awvalid, p_awready, p_wvalid, p_wready, p_arvalid, p_arready;
  logic [31:0] p_awaddr, p_wdata, p_araddr, p_prdata, p_rdata, p_pwdata;
  logic [2:0]  p_awprot, p_arprot, p_pprot;
  logic [3:0]  p_wstrb, p_pstrb;
  logic        p_bvalid, p_bready, p_rvalid, p_rready;
  logic [1:0]  p_bresp, p_rresp;
  logic        p_psel, p_penable, p_pready, p_pslverr, p_pwrite;
  logic [15:0] p_paddr;
  logic        p_s_aw_v, p_s_w_v, p_s_ar_v;

  wire b_rise = BVALID && !(p_valid && p_bvalid && !p_bready);
  wire r_rise = RVALID && !(p_valid && p_rvalid && !p_rready);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      s_aw_v <= 0; s_w_v <= 0; s_ar_v <= 0; p_valid <= 0;
    end else begin
      p_valid <= 1;
      if (b_rise) begin s_aw_v <= 0; s_w_v <= 0; end
      if (r_rise) s_ar_v <= 0;
      if (AWVALID && AWREADY) begin s_aw_v <= 1; s_aw_addr <= AWADDR; s_aw_prot <= AWPROT; end
      if (WVALID && WREADY)   begin s_w_v  <= 1; s_w_data  <= WDATA;  s_w_strb  <= WSTRB;  end
      if (ARVALID && ARREADY) begin s_ar_v <= 1; s_ar_addr <= ARADDR; s_ar_prot <= ARPROT; end
    end
    p_awvalid <= AWVALID; p_awready <= AWREADY; p_awaddr <= AWADDR; p_awprot <= AWPROT;
    p_wvalid <= WVALID; p_wready <= WREADY; p_wdata <= WDATA; p_wstrb <= WSTRB;
    p_arvalid <= ARVALID; p_arready <= ARREADY; p_araddr <= ARADDR; p_arprot <= ARPROT;
    p_bvalid <= BVALID; p_bready <= BREADY; p_bresp <= BRESP;
    p_rvalid <= RVALID; p_rready <= RREADY; p_rresp <= RRESP; p_rdata <= RDATA;
    p_psel <= PSEL; p_penable <= PENABLE; p_pready <= PREADY; p_pslverr <= PSLVERR;
    p_pwrite <= PWRITE; p_paddr <= PADDR; p_pwdata <= PWDATA; p_pstrb <= PSTRB;
    p_pprot <= PPROT; p_prdata <= PRDATA;
    p_s_aw_v <= s_aw_v; p_s_w_v <= s_w_v; p_s_ar_v <= s_ar_v;
  end

  wire p_setup  = p_valid && p_psel && !p_penable;
  wire p_wait   = p_valid && p_psel && p_penable && !p_pready;
  wire p_commit = p_valid && p_psel && p_penable && p_pready;

  always_comb begin
    // ------------------------------------------------ environment rules ----
    if (rst_n && p_valid) begin
      if (p_awvalid && !p_awready)
        assume (AWVALID && AWADDR == p_awaddr && AWPROT == p_awprot);
      if (p_wvalid && !p_wready)
        assume (WVALID && WDATA == p_wdata && WSTRB == p_wstrb);
      if (p_arvalid && !p_arready)
        assume (ARVALID && ARADDR == p_araddr && ARPROT == p_arprot);
    end

    if (!rst_n) begin
      assert (!BVALID && !RVALID && !PSEL && !PENABLE);
      assert (!AWREADY && !WREADY && !ARREADY);
    end else begin
      // ------------------------------------------- one-deep buffering ------
      assert (AWREADY == !(s_aw_v && !b_rise));
      assert (WREADY  == !(s_w_v  && !b_rise));
      assert (ARREADY == !(s_ar_v && !r_rise));

      // Inductive strengthening: the DUT buffers hold exactly the shadow
      // copies (only needed for the unbounded proof).
      if (s_aw_v && !b_rise)
        assert (fv_aw_addr == s_aw_addr[15:2] && fv_aw_prot == s_aw_prot &&
                fv_aw_bad == !addr_ok(s_aw_addr));
      if (s_w_v && !b_rise)
        assert (fv_w_data == s_w_data && fv_w_strb == s_w_strb);
      if (s_ar_v && !r_rise)
        assert (fv_ar_addr == s_ar_addr[15:2] && fv_ar_prot == s_ar_prot &&
                fv_ar_bad == !addr_ok(s_ar_addr));
      if (!p_valid) assert (!s_aw_v && !s_w_v && !s_ar_v && !BVALID && !RVALID);

      // ---------------------------------------------- APB protocol ---------
      if (PENABLE) assert (PSEL);
      if (p_setup || p_wait) begin
        assert (PSEL && PENABLE);
        assert (PADDR == p_paddr && PWRITE == p_pwrite && PWDATA == p_pwdata &&
                PSTRB == p_pstrb && PPROT == p_pprot);
      end
      if (p_commit) assert (!PSEL && !PENABLE);
      if (!p_valid) assert (!PSEL);
      if (PSEL && !PENABLE) assert (!p_setup);     // SETUP lasts exactly one cycle
      if (PSEL) begin
        // Throughout SETUP and ACCESS the transfer corresponds to a fully
        // accepted, valid request whose response slot is free.
        if (PWRITE) begin
          assert (s_aw_v && s_w_v && !BVALID);
          assert (addr_ok(s_aw_addr) && s_w_strb != 4'h0);
          assert (PADDR == s_aw_addr[15:0] && PWDATA == s_w_data);
          assert (PSTRB == s_w_strb && PPROT == s_aw_prot);
        end else begin
          assert (s_ar_v && !RVALID);
          assert (addr_ok(s_ar_addr));
          assert (PADDR == s_ar_addr[15:0] && PSTRB == 4'h0 && PPROT == s_ar_prot);
        end
      end

      // ---------------------------------------------- responses -------------
      if (p_valid && p_bvalid && !p_bready) assert (BVALID && BRESP == p_bresp);
      if (p_valid && p_rvalid && !p_rready)
        assert (RVALID && RRESP == p_rresp && RDATA == p_rdata);
      if (b_rise) begin
        assert (p_valid && p_s_aw_v && p_s_w_v);
        if (p_commit) begin
          assert (p_pwrite);
          assert (BRESP == (p_pslverr ? 2'b10 : 2'b00));
        end else begin
          // response without APB access: decode error or zero strobe only
          assert (!p_psel);
          assert (!addr_ok(s_aw_addr) || s_w_strb == 4'h0);
          assert (BRESP == (addr_ok(s_aw_addr) ? 2'b00 : 2'b11));
        end
      end
      if (r_rise) begin
        assert (p_valid && p_s_ar_v);
        if (p_commit) begin
          assert (!p_pwrite);
          assert (RRESP == (p_pslverr ? 2'b10 : 2'b00));
          assert (RDATA == (p_pslverr ? 32'h0 : p_prdata));
        end else begin
          assert (!p_psel);
          assert (!addr_ok(s_ar_addr));
          assert (RRESP == 2'b11 && RDATA == 32'h0);
        end
      end
      // a committed transfer always produces exactly its response next cycle
      if (p_commit && p_pwrite)  assert (b_rise);
      if (p_commit && !p_pwrite) assert (r_rise);
      // at most one response created per cycle and direction is implied by
      // the stability rules above; nothing is served while APB is busy
      if (p_valid && p_psel && !p_commit) assert (!b_rise && !r_rise);
    end
  end

  // reachability of the interesting situations
  always_comb begin
    if (rst_n) begin
      cover (b_rise && BRESP == 2'b10);
      cover (r_rise && RRESP == 2'b00 && RDATA == 32'hDEADBEEF);
      cover (b_rise && BRESP == 2'b11 && RVALID && !RREADY);
      cover (p_valid && p_bvalid && !p_bready && s_aw_v && s_w_v && PSEL && !PWRITE);
    end
  end
endmodule
