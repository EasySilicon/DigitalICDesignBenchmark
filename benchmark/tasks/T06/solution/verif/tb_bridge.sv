// -----------------------------------------------------------------------------
// Self-checking testbench for axi4lite_to_apb4_bridge (T06).
//
//  * Five independent AXI4-Lite channel drivers (AW, W, AR request queues with
//    individual idle gaps; B/R ready generators with programmable stall rate).
//  * APB4 slave model that only commits on PSEL && PENABLE && PREADY, with a
//    programmable 0..15 cycle ACCESS wait, random PRDATA/PSLVERR and random
//    garbage (including PREADY=1) outside of the committing cycle.
//  * Transaction scoreboard built from the observed AXI handshakes only; it
//    predicts APB side effects and AXI responses independently of the DUT.
//  * Protocol/stability/fairness/reset checkers and functional coverage bins.
//
// Select a test with +TEST=<name>, seed with +SEED=<n>; +SCALE=<k> multiplies
// the number of batches of the randomized tests.  Prints
// "TEST_PASS <name> seed=<n>" on success; any check failure prints TB_ERROR and
// terminates with $fatal.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module tb_bridge;

  // ------------------------------------------------------------ DUT hookup ---
  logic        clk;
  logic        rst_n;
  logic [31:0] AWADDR;
  logic [2:0]  AWPROT;
  logic        AWVALID;
  logic        AWREADY;
  logic [31:0] WDATA;
  logic [3:0]  WSTRB;
  logic        WVALID;
  logic        WREADY;
  logic [1:0]  BRESP;
  logic        BVALID;
  logic        BREADY;
  logic [31:0] ARADDR;
  logic [2:0]  ARPROT;
  logic        ARVALID;
  logic        ARREADY;
  logic [31:0] RDATA;
  logic [1:0]  RRESP;
  logic        RVALID;
  logic        RREADY;
  logic [15:0] PADDR;
  logic        PSEL;
  logic        PENABLE;
  logic        PWRITE;
  logic [31:0] PWDATA;
  logic [3:0]  PSTRB;
  logic [2:0]  PPROT;
  logic [31:0] PRDATA;
  logic        PREADY;
  logic        PSLVERR;

  axi4lite_to_apb4_bridge dut (.*);

  initial clk = 1'b0;
  always #5 clk = ~clk;

  // ------------------------------------------------------------ utilities ----
  string testname;
  int    seed;
  int    scale;
  int    errors;

  task automatic fail(input string msg);
    begin
      errors = errors + 1;
      $display("TB_ERROR t=%0t test=%0s seed=%0d : %0s", $time, testname, seed, msg);
      $display("TEST_FAIL %0s seed=%0d", testname, seed);
      $fatal(1, "self-check failed");
    end
  endtask

  // Two independent xorshift32 generators: one owned by the cycle process
  // (drivers / slave model), one owned by the test-sequence thread.  Results
  // are therefore identical on every simulator.
  reg [31:0] rs_m, rs_t;

  function automatic [31:0] xs32(input [31:0] s);
    reg [31:0] x;
    begin
      x = s;
      x = x ^ (x << 13);
      x = x ^ (x >> 17);
      x = x ^ (x << 5);
      xs32 = x;
    end
  endfunction

  function automatic int rm(input int n);       // cycle process: [0, n)
    begin
      rs_m = xs32(rs_m);
      rm = (n <= 0) ? 0 : int'((rs_m >> 3) % n);
    end
  endfunction

  function automatic int rt(input int n);       // test thread: [0, n)
    begin
      rs_t = xs32(rs_t);
      rt = (n <= 0) ? 0 : int'((rs_t >> 3) % n);
    end
  endfunction

  function automatic [31:0] rt32();
    begin
      rs_t = xs32(rs_t);
      rt32 = rs_t ^ {rs_t[7:0], rs_t[31:8]};
    end
  endfunction

  function automatic [31:0] rm32();
    begin
      rs_m = xs32(rs_m);
      rm32 = rs_m ^ {rs_m[7:0], rs_m[31:8]};
    end
  endfunction

  // ---------------------------------------------------------------- knobs ----
  int k_bready_pct;     // probability (percent) that BREADY is high in a cycle
  int k_rready_pct;
  int k_wait_min;       // APB ACCESS wait cycles, uniformly in [min, max]
  int k_wait_max;
  int k_slverr_pct;     // probability of PSLVERR on a committing access
  bit k_hold_in_reset;  // master keeps VALID asserted through reset
  bit k_expect_alt;     // directed: APB directions must strictly alternate
  bit k_garbage;        // drive garbage on idle payload/PREADY/PSLVERR

  // -------------------------------------------------- stimulus queues --------
  // {gap[7:0], prot[2:0], addr[31:0]}
  reg [42:0] aw_q[$];
  reg [42:0] ar_q[$];
  // {gap[7:0], strb[3:0], data[31:0]}
  reg [43:0] w_q[$];

  bit        aw_have, w_have, ar_have;
  int        aw_gap, w_gap, ar_gap;
  reg [34:0] aw_item, ar_item;
  reg [35:0] w_item;
  reg [42:0] t43;
  reg [43:0] t44;

  // -------------------------------------------------- scoreboard state -------
  reg [34:0] sb_aw[$];            // {prot, addr} of accepted AW beats
  reg [35:0] sb_w[$];             // {strb, data} of accepted W beats
  reg [34:0] sb_ar[$];            // {prot, addr} of accepted AR beats
  bit        hw_started, hw_done; // head write: APB started / committed
  reg [1:0]  hw_resp;
  bit        hr_started, hr_done; // head read
  reg [1:0]  hr_resp;
  reg [31:0] hr_data;
  int        awb, wb, arb;        // shadow of DUT request-buffer occupancy

  // previous-cycle samples
  bit        p_bvalid, p_bready, p_rvalid, p_rready, p_psel;
  reg [1:0]  p_bresp, p_rresp;
  reg [31:0] p_rdata;
  bit        p_wr_req, p_rd_req;

  // APB monitor / slave model
  int        apb_st;              // 0 idle, 1 setup seen, 2 access waiting
  reg [15:0] s_addr;
  reg [31:0] s_wdata;
  reg [3:0]  s_strb;
  reg [2:0]  s_prot;
  bit        s_write;
  int        sl_wait;
  bit        sl_err;
  reg [31:0] sl_data;
  int        acc_cycles;

  // arbitration reference
  bit        tb_pref_rd;
  int        w_starve, r_starve;
  bit        last_apb_valid, last_apb_write;
  bit        first_apb_seen, first_apb_write;

  // statistics / coverage
  int n_aw, n_w, n_ar, n_b, n_r, n_apb_w, n_apb_r, n_resets;
  int cov_aw_first, cov_w_first, cov_simul;
  int cov_b_okay, cov_b_slverr, cov_b_decerr, cov_b_zstrb;
  int cov_r_okay, cov_r_slverr, cov_r_decerr;
  int cov_wait[16];
  int cov_strb[16];
  int cov_prot_w[8];
  int cov_prot_r[8];
  int cov_b_stall, cov_r_stall;
  int cov_tie_w, cov_tie_r;
  int cov_rst_idle, cov_rst_setup, cov_rst_access, cov_rst_b, cov_rst_r;
  int cov_rst_aw_only, cov_rst_w_only, cov_rst_ar;
  int cov_w_during_rd, cov_ar_during_wr;
  int idle_cycles, stall_cycles;

  // scratch
  bit        b_rise, r_rise, g_w, g_r, hv, hn, wr_req_mid, rd_req_mid;
  int        grant_cnt;
  reg [1:0]  exp_resp;
  reg [31:0] exp_data;
  reg [34:0] ha;
  reg [35:0] hd;
  bit        aw_nv, w_nv, ar_nv;
  bit        nxt_ready;
  bit        progress;

  function automatic bit addr_ok(input [31:0] a);
    addr_ok = (a[31:16] == 16'h0) && (a[1:0] == 2'b00);
  endfunction

  task automatic flush_all;
    begin
      sb_aw.delete(); sb_w.delete(); sb_ar.delete();
      hw_started = 0; hw_done = 0; hw_resp = 0;
      hr_started = 0; hr_done = 0; hr_resp = 0; hr_data = 0;
      awb = 0; wb = 0; arb = 0;
      p_bvalid = 0; p_bready = 0; p_rvalid = 0; p_rready = 0; p_psel = 0;
      p_bresp = 0; p_rresp = 0; p_rdata = 0; p_wr_req = 0; p_rd_req = 0;
      apb_st = 0; sl_wait = 0; acc_cycles = 0;
      tb_pref_rd = 0; w_starve = 0; r_starve = 0;
      last_apb_valid = 0; first_apb_seen = 0;
      stall_cycles = 0;
    end
  endtask

  // ------------------------------------------------ AXI request drivers ------
  // in_reset=1 is only used with k_hold_in_reset: VALID may be raised/held but
  // no handshake is evaluated (READY must be low, checked elsewhere).
  task automatic drive_axi(input bit in_reset);
    begin
      // AW
      aw_nv = AWVALID;
      if (!in_reset && AWVALID && AWREADY) begin aw_nv = 0; aw_have = 0; end
      if (!aw_have && aw_q.size() != 0) begin
        t43 = aw_q.pop_front(); aw_have = 1; aw_gap = int'(t43[42:35]); aw_item = t43[34:0];
      end
      if (aw_have && !aw_nv) begin
        if (aw_gap == 0) begin
          aw_nv = 1; AWADDR <= aw_item[31:0]; AWPROT <= aw_item[34:32];
        end else aw_gap = aw_gap - 1;
      end
      if (!aw_nv && k_garbage) begin AWADDR <= rm32(); AWPROT <= 3'(rm(8)); end
      AWVALID <= aw_nv;
      // W
      w_nv = WVALID;
      if (!in_reset && WVALID && WREADY) begin w_nv = 0; w_have = 0; end
      if (!w_have && w_q.size() != 0) begin
        t44 = w_q.pop_front(); w_have = 1; w_gap = int'(t44[43:36]); w_item = t44[35:0];
      end
      if (w_have && !w_nv) begin
        if (w_gap == 0) begin
          w_nv = 1; WDATA <= w_item[31:0]; WSTRB <= w_item[35:32];
        end else w_gap = w_gap - 1;
      end
      if (!w_nv && k_garbage) begin WDATA <= rm32(); WSTRB <= 4'(rm(16)); end
      WVALID <= w_nv;
      // AR
      ar_nv = ARVALID;
      if (!in_reset && ARVALID && ARREADY) begin ar_nv = 0; ar_have = 0; end
      if (!ar_have && ar_q.size() != 0) begin
        t43 = ar_q.pop_front(); ar_have = 1; ar_gap = int'(t43[42:35]); ar_item = t43[34:0];
      end
      if (ar_have && !ar_nv) begin
        if (ar_gap == 0) begin
          ar_nv = 1; ARADDR <= ar_item[31:0]; ARPROT <= ar_item[34:32];
        end else ar_gap = ar_gap - 1;
      end
      if (!ar_nv && k_garbage) begin ARADDR <= rm32(); ARPROT <= 3'(rm(8)); end
      ARVALID <= ar_nv;
    end
  endtask

  task automatic grant(input bit is_write);
    begin
      grant_cnt = grant_cnt + 1;
      if (is_write) g_w = 1; else g_r = 1;
    end
  endtask

  // ------------------------------------------------- main cycle process ------
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      flush_all();
      BREADY <= 1'b0;
      RREADY <= 1'b0;
      PREADY <= 1'b0;
      PSLVERR <= 1'b0;
      if (!k_hold_in_reset) begin
        aw_q.delete(); w_q.delete(); ar_q.delete();
        aw_have = 0; w_have = 0; ar_have = 0;
        AWVALID <= 1'b0; WVALID <= 1'b0; ARVALID <= 1'b0;
      end else begin
        drive_axi(1'b1);
      end
    end else begin
      progress  = 0;
      grant_cnt = 0; g_w = 0; g_r = 0;

      // ---- response-channel stability under backpressure (AC-36) ----------
      if (p_bvalid && !p_bready) begin
        cov_b_stall = cov_b_stall + 1;
        if (BVALID !== 1'b1) fail("BVALID dropped before BREADY");
        if (BRESP !== p_bresp) fail("BRESP changed while stalled");
      end
      if (p_rvalid && !p_rready) begin
        cov_r_stall = cov_r_stall + 1;
        if (RVALID !== 1'b1) fail("RVALID dropped before RREADY");
        if (RRESP !== p_rresp) fail("RRESP changed while stalled");
        if (RDATA !== p_rdata) fail("RDATA changed while stalled");
      end
      if (BVALID === 1'bx || RVALID === 1'bx || PSEL === 1'bx || PENABLE === 1'bx ||
          AWREADY === 1'bx || WREADY === 1'bx || ARREADY === 1'bx)
        fail("X on a control output");
      b_rise = BVALID && !(p_bvalid && !p_bready);
      r_rise = RVALID && !(p_rvalid && !p_rready);

      // ---- B channel -------------------------------------------------------
      if (BVALID) begin
        if (sb_aw.size() == 0 || sb_w.size() == 0)
          fail("BVALID without a complete accepted write (ghost/early response)");
        ha = sb_aw[0]; hd = sb_w[0];
        hv = addr_ok(ha[31:0]);
        hn = hv && (hd[35:32] != 4'h0);
        if (hn && !hw_done) fail("BVALID before the APB write committed");
        exp_resp = hn ? hw_resp : (hv ? 2'b00 : 2'b11);
        if (BRESP !== exp_resp)
          fail($sformatf("BRESP expected=%b actual=%b addr=%h strb=%h", exp_resp, BRESP,
                         ha[31:0], hd[35:32]));
        if (b_rise) begin
          if (awb == 0 || wb == 0) fail("internal: write buffer shadow underflow");
          awb = awb - 1; wb = wb - 1;
          if (!hn) grant(1'b1);
        end
        if (BREADY) begin
          progress = 1;
          n_b = n_b + 1;
          if (!hv) cov_b_decerr = cov_b_decerr + 1;
          else if (!hn) cov_b_zstrb = cov_b_zstrb + 1;
          else if (hw_resp == 2'b10) cov_b_slverr = cov_b_slverr + 1;
          else cov_b_okay = cov_b_okay + 1;
          void'(sb_aw.pop_front()); void'(sb_w.pop_front());
          hw_started = 0; hw_done = 0;
        end
      end

      // ---- R channel -------------------------------------------------------
      if (RVALID) begin
        if (sb_ar.size() == 0) fail("RVALID without an accepted read (ghost response)");
        ha = sb_ar[0];
        hv = addr_ok(ha[31:0]);
        if (hv && !hr_done) fail("RVALID before the APB read committed");
        exp_resp = hv ? hr_resp : 2'b11;
        exp_data = (hv && hr_resp == 2'b00) ? hr_data : 32'h0;
        if (RRESP !== exp_resp)
          fail($sformatf("RRESP expected=%b actual=%b addr=%h", exp_resp, RRESP, ha[31:0]));
        if (RDATA !== exp_data)
          fail($sformatf("RDATA expected=%h actual=%h addr=%h", exp_data, RDATA, ha[31:0]));
        if (r_rise) begin
          if (arb == 0) fail("internal: read buffer shadow underflow");
          arb = arb - 1;
          if (!hv) grant(1'b0);
        end
        if (RREADY) begin
          progress = 1;
          n_r = n_r + 1;
          if (!hv) cov_r_decerr = cov_r_decerr + 1;
          else if (hr_resp == 2'b10) cov_r_slverr = cov_r_slverr + 1;
          else cov_r_okay = cov_r_okay + 1;
          void'(sb_ar.pop_front());
          hr_started = 0; hr_done = 0;
        end
      end

      // ---- one-deep, independent request buffers (AC-35) -------------------
      // A channel is ready exactly when its own buffer is empty, regardless
      // of what the other channels are doing.
      if (AWREADY !== (awb == 0)) fail("AWREADY does not reflect AW buffer occupancy");
      if (WREADY  !== (wb  == 0)) fail("WREADY does not reflect W buffer occupancy");
      if (ARREADY !== (arb == 0)) fail("ARREADY does not reflect AR buffer occupancy");
      wr_req_mid = (awb != 0) && (wb != 0) && !BVALID;
      rd_req_mid = (arb != 0) && !RVALID;

      // ---- APB protocol and payload (AC-32/33/36) --------------------------
      if (PENABLE && !PSEL) fail("PENABLE without PSEL");
      if (PSEL && !PENABLE) begin
        // SETUP
        if (apb_st != 0) fail("APB SETUP while a transfer is in progress / SETUP > 1 cycle");
        progress = 1;
        if (^{PADDR, PWRITE, PWDATA, PSTRB, PPROT} === 1'bx) fail("X on APB payload in SETUP");
        if (PWRITE) begin
          if (sb_aw.size() == 0 || sb_w.size() == 0) fail("APB write without accepted AW+W");
          ha = sb_aw[0]; hd = sb_w[0];
          if (!addr_ok(ha[31:0])) fail("APB write issued for an invalid address");
          if (hd[35:32] == 4'h0) fail("APB write issued for a zero-strobe write");
          if (hw_started) fail("second APB write for one AXI write");
          if (BVALID) fail("APB write started while a B response is outstanding");
          if (PADDR !== ha[15:0]) fail($sformatf("PADDR(w) exp=%h act=%h", ha[15:0], PADDR));
          if (PWDATA !== hd[31:0]) fail($sformatf("PWDATA exp=%h act=%h", hd[31:0], PWDATA));
          if (PSTRB !== hd[35:32]) fail($sformatf("PSTRB exp=%h act=%h", hd[35:32], PSTRB));
          if (PPROT !== ha[34:32]) fail($sformatf("PPROT(w) exp=%h act=%h", ha[34:32], PPROT));
          hw_started = 1;
          cov_strb[hd[35:32]] = cov_strb[hd[35:32]] + 1;
          cov_prot_w[ha[34:32]] = cov_prot_w[ha[34:32]] + 1;
          grant(1'b1);
        end else begin
          if (sb_ar.size() == 0) fail("APB read without accepted AR");
          ha = sb_ar[0];
          if (!addr_ok(ha[31:0])) fail("APB read issued for an invalid address");
          if (hr_started) fail("second APB read for one AXI read");
          if (RVALID) fail("APB read started while an R response is outstanding");
          if (PADDR !== ha[15:0]) fail($sformatf("PADDR(r) exp=%h act=%h", ha[15:0], PADDR));
          if (PSTRB !== 4'h0) fail("PSTRB must be zero for reads");
          if (PPROT !== ha[34:32]) fail($sformatf("PPROT(r) exp=%h act=%h", ha[34:32], PPROT));
          hr_started = 1;
          cov_prot_r[ha[34:32]] = cov_prot_r[ha[34:32]] + 1;
          grant(1'b0);
        end
        if (k_expect_alt && last_apb_valid && last_apb_write == PWRITE)
          fail("APB directions did not alternate under continuous two-way load");
        if (!first_apb_seen) begin first_apb_seen = 1; first_apb_write = PWRITE; end
        last_apb_valid = 1; last_apb_write = PWRITE;
        s_addr = PADDR; s_wdata = PWDATA; s_strb = PSTRB; s_prot = PPROT; s_write = PWRITE;
        apb_st = 1; acc_cycles = 0;
      end else if (PSEL && PENABLE) begin
        // ACCESS
        if (apb_st == 0) fail("APB ACCESS without SETUP");
        if (PADDR !== s_addr || PWDATA !== s_wdata || PSTRB !== s_strb ||
            PPROT !== s_prot || PWRITE !== s_write)
          fail("APB address/control/write data changed between SETUP and end of ACCESS");
        if (PREADY) begin
          progress = 1;
          if (acc_cycles != sl_wait) fail("internal: slave wait bookkeeping");
          cov_wait[sl_wait] = cov_wait[sl_wait] + 1;
          if (s_write) begin
            n_apb_w = n_apb_w + 1;
            hw_done = 1; hw_resp = PSLVERR ? 2'b10 : 2'b00;
            if (arb != 0) cov_ar_during_wr = cov_ar_during_wr + 1;
          end else begin
            n_apb_r = n_apb_r + 1;
            hr_done = 1; hr_resp = PSLVERR ? 2'b10 : 2'b00; hr_data = PRDATA;
            if (wb != 0) cov_w_during_rd = cov_w_during_rd + 1;
          end
          apb_st = 0;
        end else begin
          acc_cycles = acc_cycles + 1;
          if (acc_cycles > 15) fail("internal: ACCESS wait longer than 15");
          apb_st = 2;
        end
      end else begin
        if (apb_st != 0) fail("APB transfer disappeared before PREADY");
      end

      // ---- arbitration / fairness (AC-35) -----------------------------------
      // A grant decided in cycle N-1 becomes visible in cycle N either as an
      // APB SETUP or as a response that needs no APB access.
      if (grant_cnt > 1) fail("more than one transaction served in a cycle");
      if (grant_cnt == 1) begin
        if (g_w) begin
          if (!p_wr_req) fail("write served without a complete, eligible write request");
          if (p_rd_req) begin
            if (tb_pref_rd) fail("write served although the pending read had priority");
            cov_tie_w = cov_tie_w + 1;
            r_starve = r_starve + 1;
            if (r_starve > 1) fail("read starved by consecutive writes");
          end
          w_starve = 0;
          tb_pref_rd = 1;
        end else begin
          if (!p_rd_req) fail("read served without an eligible read request");
          if (p_wr_req) begin
            if (!tb_pref_rd) fail("read served although the pending write had priority");
            cov_tie_r = cov_tie_r + 1;
            w_starve = w_starve + 1;
            if (w_starve > 1) fail("write starved by consecutive reads");
          end
          r_starve = 0;
          tb_pref_rd = 0;
        end
      end else if (!p_psel && (p_wr_req || p_rd_req)) begin
        fail("bridge idle with an eligible request but nothing was served");
      end

      // ---- request handshakes ------------------------------------------------
      if (AWVALID && AWREADY) begin
        progress = 1;
        if (WVALID && WREADY && sb_w.size() == sb_aw.size()) cov_simul = cov_simul + 1;
        else if (sb_w.size() > sb_aw.size()) cov_w_first = cov_w_first + 1;
        else cov_aw_first = cov_aw_first + 1;
      end
      if (AWVALID && AWREADY) begin
        sb_aw.push_back({AWPROT, AWADDR}); awb = awb + 1; n_aw = n_aw + 1;
      end
      if (WVALID && WREADY) begin
        progress = 1;
        sb_w.push_back({WSTRB, WDATA}); wb = wb + 1; n_w = n_w + 1;
      end
      if (ARVALID && ARREADY) begin
        progress = 1;
        sb_ar.push_back({ARPROT, ARADDR}); arb = arb + 1; n_ar = n_ar + 1;
      end
      if (awb > 1 || wb > 1 || arb > 1) fail("more than one request buffered per channel");

      // ---- liveness watchdog ---------------------------------------------------
      if (progress || (sb_aw.size() == 0 && sb_w.size() == 0 && sb_ar.size() == 0 &&
                       !AWVALID && !WVALID && !ARVALID))
        stall_cycles = 0;
      else begin
        stall_cycles = stall_cycles + 1;
        if (stall_cycles > 3000) fail("no progress for 3000 cycles with work outstanding");
      end

      // ---- remember this cycle ---------------------------------------------------
      p_bvalid = BVALID; p_bready = BREADY; p_bresp = BRESP;
      p_rvalid = RVALID; p_rready = RREADY; p_rresp = RRESP; p_rdata = RDATA;
      p_psel = PSEL; p_wr_req = wr_req_mid; p_rd_req = rd_req_mid;

      // ---- APB slave model: drive the next cycle ------------------------------------
      nxt_ready = 0;
      if (PSEL && !PENABLE) begin
        sl_wait = k_wait_min + rm(k_wait_max - k_wait_min + 1);
        sl_err  = (rm(100) < k_slverr_pct);
        sl_data = rm32();
        nxt_ready = (sl_wait == 0);
        if (nxt_ready) begin
          PREADY <= 1'b1; PRDATA <= sl_data; PSLVERR <= sl_err;
        end else begin
          PREADY <= 1'b0; PRDATA <= rm32(); PSLVERR <= k_garbage ? 1'(rm(2)) : 1'b0;
        end
      end else if (PSEL && PENABLE && !PREADY) begin
        nxt_ready = (acc_cycles == sl_wait);
        if (nxt_ready) begin
          PREADY <= 1'b1; PRDATA <= sl_data; PSLVERR <= sl_err;
        end else begin
          PREADY <= 1'b0; PRDATA <= rm32(); PSLVERR <= k_garbage ? 1'(rm(2)) : 1'b0;
        end
      end else begin
        // idle or SETUP next: PREADY/PSLVERR/PRDATA are don't-care for the DUT
        PREADY  <= k_garbage ? 1'(rm(2)) : 1'b0;
        PSLVERR <= k_garbage ? 1'(rm(2)) : 1'b0;
        PRDATA  <= rm32();
      end

      // ---- AXI response-ready generators ------------------------------------------------
      BREADY <= (rm(100) < k_bready_pct);
      RREADY <= (rm(100) < k_rready_pct);

      // ---- AXI request drivers ------------------------------------------------------------
      drive_axi(1'b0);
    end
  end

  // ------------------------------------------------------- reset checkers ----
  task automatic chk_reset_outputs(input string where);
    begin
      if (BVALID !== 1'b0 || RVALID !== 1'b0)
        fail({"response VALID not cancelled by reset: ", where});
      if (PSEL !== 1'b0 || PENABLE !== 1'b0)
        fail({"APB transfer not cancelled by reset: ", where});
      if (AWREADY !== 1'b0 || WREADY !== 1'b0 || ARREADY !== 1'b0)
        fail({"READY high while reset is asserted: ", where});
    end
  endtask

  always @(negedge rst_n) begin
    #0.5;
    if (!rst_n) chk_reset_outputs("0.5ns after assertion, no clock edge");
  end

  always @(posedge clk) begin
    if (!rst_n) chk_reset_outputs("clock edge during reset");
  end

  always @(posedge rst_n) begin
    #0.5;
    if (BVALID !== 1'b0 || RVALID !== 1'b0 || PSEL !== 1'b0 || PENABLE !== 1'b0)
      fail("reset release produced activity before a clock edge");
  end

  // ============================================================ test thread ==
  int gap_aw_max, gap_w_max, gap_ar_max;   // random-batch idle gaps
  int pct_bad_addr, pct_zero_strb;

  task automatic tick(input int n);
    begin
      repeat (n) @(negedge clk);
    end
  endtask

  task automatic push_aw(input [31:0] addr, input [2:0] prot, input int gap);
    aw_q.push_back({8'(gap), prot, addr});
  endtask

  task automatic push_w(input [31:0] data, input [3:0] strb, input int gap);
    w_q.push_back({8'(gap), strb, data});
  endtask

  task automatic push_wr(input [31:0] addr, input [31:0] data, input [3:0] strb,
                         input [2:0] prot, input int g_aw, input int g_w_);
    begin
      push_aw(addr, prot, g_aw);
      push_w(data, strb, g_w_);
    end
  endtask

  task automatic push_rd(input [31:0] addr, input [2:0] prot, input int gap);
    ar_q.push_back({8'(gap), prot, addr});
  endtask

  function automatic bit tb_idle();
    tb_idle = (aw_q.size() == 0) && (w_q.size() == 0) && (ar_q.size() == 0) &&
              !aw_have && !w_have && !ar_have &&
              (sb_aw.size() == 0) && (sb_w.size() == 0) && (sb_ar.size() == 0) &&
              (apb_st == 0) && !PSEL && !BVALID && !RVALID &&
              !AWVALID && !WVALID && !ARVALID;
  endfunction

  task automatic wait_idle(input int max_cycles);
    int cnt, quiet;
    begin
      cnt = 0; quiet = 0;
      while (quiet < 3) begin
        @(negedge clk);
        if (tb_idle()) quiet = quiet + 1; else quiet = 0;
        cnt = cnt + 1;
        if (cnt > max_cycles) fail("wait_idle timeout: transactions did not drain");
      end
    end
  endtask

  // Assert reset asynchronously.  Called right after a falling clock edge;
  // off_ns in 1..4 hits the current cycle before the rising edge, 6..9 hits
  // just after the next rising edge.  Neither edge of rst_n coincides with a
  // rising clock edge.
  task automatic apply_reset(input int off_ns, input int width_ns);
    int w;
    begin
      if ((off_ns % 10) == 5) off_ns = off_ns + 1;
      w = (width_ns < 1) ? 1 : width_ns;
      if (((off_ns + w) % 10) == 5) w = w + 1;
      #(off_ns);
      if (PSEL && !PENABLE)      cov_rst_setup  = cov_rst_setup + 1;
      else if (PSEL && PENABLE)  cov_rst_access = cov_rst_access + 1;
      else                       cov_rst_idle   = cov_rst_idle + 1;
      if (BVALID) cov_rst_b = cov_rst_b + 1;
      if (RVALID) cov_rst_r = cov_rst_r + 1;
      if (!AWREADY && WREADY)  cov_rst_aw_only = cov_rst_aw_only + 1;
      if (AWREADY && !WREADY)  cov_rst_w_only  = cov_rst_w_only + 1;
      if (!ARREADY)            cov_rst_ar      = cov_rst_ar + 1;
      rst_n = 1'b0;
      n_resets = n_resets + 1;
      #(w);
      rst_n = 1'b1;
      @(negedge clk);
    end
  endtask

  task automatic set_defaults;
    begin
      k_bready_pct = 100; k_rready_pct = 100;
      k_wait_min = 0; k_wait_max = 0; k_slverr_pct = 0;
      k_hold_in_reset = 0; k_expect_alt = 0; k_garbage = 1;
      gap_aw_max = 0; gap_w_max = 0; gap_ar_max = 0;
      pct_bad_addr = 20; pct_zero_strb = 10;
    end
  endtask

  function automatic [31:0] rand_addr();
    reg [31:0] a;
    int sel;
    begin
      a = rt32();
      sel = rt(100);
      if (sel >= pct_bad_addr) begin
        // valid: in range and aligned, with corner values sprinkled in
        a = {16'h0, a[15:2], 2'b00};
        case (rt(16))
          0: a = 32'h0000_0000;
          1: a = 32'h0000_FFFC;
          default: ;
        endcase
      end else begin
        case (rt(8))
          0: a = {16'h0, a[15:2], 2'b01};          // unaligned, in range
          1: a = {16'h0, a[15:2], 2'b10};
          2: a = {16'h0, a[15:2], 2'b11};
          3: a = 32'h0001_0000 | {16'h0, a[15:2], 2'b00};  // just out of range
          4: a = {a[31:16] | 16'h8000, a[15:2], 2'b00};    // far out of range, aligned
          5: a = 32'h0001_0000 << rt(16);                  // single high bit
          6: a = {16'h0, 14'h0, a[1:0] | 2'b01};           // tiny unaligned
          default: a = a | 32'h0100_0001;                  // both
        endcase
      end
      rand_addr = a;
    end
  endfunction

  task automatic push_random(input int n_wr, input int n_rd);
    reg [3:0] strb;
    begin
      repeat (n_wr) begin
        strb = 4'(rt(16));
        if (rt(100) < pct_zero_strb) strb = 4'h0;
        else if (rt(4) == 0) strb = 4'hF;
        push_wr(rand_addr(), rt32(), strb, 3'(rt(8)), rt(gap_aw_max + 1), rt(gap_w_max + 1));
      end
      repeat (n_rd) push_rd(rand_addr(), 3'(rt(8)), rt(gap_ar_max + 1));
    end
  endtask

  task automatic require_cov(input bit cond, input string what);
    if (!cond) fail({"coverage goal not reached: ", what});
  endtask

  // ------------------------------------------------------------- tests -------
  // AC-32/33/34: directed payload, strobe, protection and response mapping.
  task automatic test_directed_basic;
    int i, n0, n1;
    begin
      // every strobe pattern (incl. zero) x a few protections, zero wait
      for (i = 0; i < 16; i = i + 1) begin
        push_wr(32'h0000_0100 + 4 * i, 32'hA5A5_0000 + i, 4'(i), 3'(i), 0, 0);
        wait_idle(200);
      end
      if (n_apb_w != 15) fail("zero-strobe write must not reach APB (expected 15 APB writes)");
      // every protection value on writes and reads
      for (i = 0; i < 8; i = i + 1) begin
        push_wr(32'h0000_2000 + 4 * i, rt32(), 4'hF, 3'(i), 0, 0);
        push_rd(32'h0000_3000 + 4 * i, 3'(7 - i), 0);
        wait_idle(200);
      end
      // aperture corners: lowest and highest valid word
      push_wr(32'h0000_0000, 32'h0123_4567, 4'hF, 3'b000, 0, 0);
      push_wr(32'h0000_FFFC, 32'h89AB_CDEF, 4'h3, 3'b111, 0, 0);
      push_rd(32'h0000_0000, 3'b001, 0);
      push_rd(32'h0000_FFFC, 3'b110, 0);
      wait_idle(400);
      // invalid requests: no APB side effect, DECERR
      n0 = n_apb_w; n1 = n_apb_r;
      push_wr(32'h0000_0001, 32'h1, 4'hF, 3'b000, 0, 0);
      push_wr(32'h0000_0002, 32'h2, 4'hF, 3'b000, 0, 0);
      push_wr(32'h0000_FFFF, 32'h3, 4'hF, 3'b000, 0, 0);
      push_wr(32'h0001_0000, 32'h4, 4'hF, 3'b000, 0, 0);
      push_wr(32'h8000_0010, 32'h5, 4'hF, 3'b000, 0, 0);
      push_wr(32'hFFFF_FFFC, 32'h6, 4'hF, 3'b000, 0, 0);
      push_wr(32'h0001_0000, 32'h7, 4'h0, 3'b000, 0, 0);   // invalid + zero strobe
      push_rd(32'h0000_0001, 3'b000, 0);
      push_rd(32'h0000_0002, 3'b000, 0);
      push_rd(32'h0000_0003, 3'b000, 0);
      push_rd(32'h0001_0000, 3'b000, 0);
      push_rd(32'h0002_0010, 3'b000, 0);
      push_rd(32'hFFFF_FFFC, 3'b000, 0);
      for (i = 16; i < 32; i = i + 1) begin
        push_wr(32'h1 << i, 32'hDEAD_0000 + i, 4'hF, 3'b010, 0, 0);
        push_rd(32'h1 << i, 3'b010, 0);
      end
      wait_idle(2000);
      if (n_apb_w != n0 || n_apb_r != n1) fail("invalid address caused an APB access");
      if (cov_b_decerr != 23 || cov_r_decerr != 22) fail("unexpected DECERR count");
      // SLVERR mapping on both directions, with and without wait states
      k_slverr_pct = 100;
      push_wr(32'h0000_0020, 32'hCAFE_F00D, 4'hF, 3'b101, 0, 0);
      push_rd(32'h0000_0020, 3'b011, 0);
      wait_idle(200);
      k_wait_min = 3; k_wait_max = 3;
      push_wr(32'h0000_0024, 32'hCAFE_F00E, 4'h9, 3'b101, 0, 0);
      push_rd(32'h0000_0024, 3'b011, 0);
      wait_idle(200);
      if (cov_b_slverr != 2 || cov_r_slverr != 2) fail("unexpected SLVERR count");
      k_slverr_pct = 0;
      // back to OKAY: the error must not stick
      push_wr(32'h0000_0028, 32'h1111_2222, 4'hF, 3'b000, 0, 0);
      push_rd(32'h0000_0028, 3'b000, 0);
      wait_idle(200);
      // zero-strobe write between normal ones, with slow B acceptance
      k_bready_pct = 20;
      n0 = n_apb_w;
      push_wr(32'h0000_0040, 32'h1, 4'hF, 3'b001, 0, 0);
      push_wr(32'h0000_0044, 32'h2, 4'h0, 3'b010, 0, 0);
      push_wr(32'h0000_0048, 32'h3, 4'h8, 3'b011, 0, 0);
      wait_idle(500);
      if (n_apb_w != n0 + 2) fail("zero-strobe write reached APB");
      for (i = 0; i < 16; i = i + 1) require_cov(i == 0 || cov_strb[i] != 0, "every non-zero PSTRB");
      for (i = 0; i < 8; i = i + 1) require_cov(cov_prot_w[i] != 0 && cov_prot_r[i] != 0, "every PPROT");
    end
  endtask

  // AC-35: AW/W ordering independence and read/write round robin.
  task automatic test_directed_order;
    int d, n0, cyc;
    begin
      // AW leads W by d cycles, then W leads AW by d cycles
      for (d = 1; d <= 20; d = d + 1) begin
        push_wr(32'h0000_1000 + 4 * d, 32'h1000_0000 + d, 4'hF, 3'(d), 0, d);
        wait_idle(300);
        push_wr(32'h0000_1100 + 4 * d, 32'h2000_0000 + d, 4'h6, 3'(d), d, 0);
        wait_idle(300);
      end
      if (cov_aw_first != 20 || cov_w_first != 20) fail("AW-first / W-first scenarios not produced");
      // simultaneous
      push_wr(32'h0000_1200, 32'h3000_0000, 4'hF, 3'b000, 0, 0);
      wait_idle(300);
      if (cov_simul != 1) fail("simultaneous AW/W scenario not produced");
      // AW alone must be buffered (AWREADY drops) while nothing else happens,
      // and W alone likewise; no APB access may start from half a write.
      n0 = n_apb_w;
      push_aw(32'h0000_1300, 3'b100, 0);
      tick(10);
      if (AWREADY !== 1'b0 || WREADY !== 1'b1) fail("isolated AW was not buffered independently");
      if (n_apb_w != n0 || PSEL) fail("APB activity from an isolated AW");
      // reads keep flowing while half a write is parked
      push_rd(32'h0000_1304, 3'b001, 0);
      push_rd(32'h0000_1308, 3'b010, 0);
      tick(12);
      if (n_r != n_ar || n_ar == 0) fail("reads blocked by an isolated AW");
      push_w(32'h4000_0000, 4'hF, 0);
      wait_idle(300);
      if (n_apb_w != n0 + 1) fail("write did not complete after late W");
      push_w(32'h5000_0000, 4'hC, 0);
      tick(10);
      if (WREADY !== 1'b0 || AWREADY !== 1'b1) fail("isolated W was not buffered independently");
      if (n_apb_w != n0 + 1 || PSEL) fail("APB activity from an isolated W");
      push_rd(32'h0000_1310, 3'b011, 0);
      tick(8);
      push_aw(32'h0000_1314, 3'b101, 0);
      wait_idle(300);
      if (n_apb_w != n0 + 2) fail("write did not complete after late AW");

      // initial preference: after reset AW, W and AR arrive together -> write first
      apply_reset(2, 23);
      push_wr(32'h0000_1400, 32'h6000_0000, 4'hF, 3'b000, 0, 0);
      push_rd(32'h0000_1404, 3'b000, 0);
      wait_idle(300);
      if (!first_apb_seen || !first_apb_write) fail("write was not preferred after reset");
      // ... and a lone read does not have to wait for a write
      apply_reset(3, 12);
      push_rd(32'h0000_1408, 3'b000, 0);
      wait_idle(300);
      if (!first_apb_seen || first_apb_write) fail("lone read after reset not served");

      // continuous two-way load with always-ready responses: strict W,R,W,R
      apply_reset(2, 23);
      k_expect_alt = 1;
      for (d = 0; d < 64; d = d + 1) begin
        push_wr(32'h0000_2000 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
        push_rd(32'h0000_4000 + 4 * d, 3'(d), 0);
      end
      wait_idle(2000);
      if (!first_apb_write) fail("alternation did not start with a write");
      k_wait_min = 0; k_wait_max = 5;
      for (d = 0; d < 64; d = d + 1) begin
        push_wr(32'h0000_2000 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
        push_rd(32'h0000_4000 + 4 * d, 3'(d), 0);
      end
      wait_idle(4000);
      k_expect_alt = 0;
      // read-only and write-only streams are not throttled by the idle side
      k_wait_max = 0;
      for (d = 0; d < 32; d = d + 1) push_rd(32'h0000_5000 + 4 * d, 3'(d), 0);
      wait_idle(1000);
      for (d = 0; d < 32; d = d + 1) push_wr(32'h0000_6000 + 4 * d, rt32(), 4'(d | 1), 3'(d), 0, 0);
      wait_idle(1000);
      // writes cannot starve reads while B is stalled, and vice versa
      k_bready_pct = 0;
      for (d = 0; d < 4; d = d + 1) push_wr(32'h0000_7000 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
      for (d = 0; d < 16; d = d + 1) push_rd(32'h0000_7100 + 4 * d, 3'(d), 0);
      tick(120);
      if (n_ar != n_r) fail("reads did not complete while B was stalled");
      k_bready_pct = 100;
      wait_idle(500);
      k_rready_pct = 0;
      for (d = 0; d < 4; d = d + 1) push_rd(32'h0000_7200 + 4 * d, 3'(d), 0);
      for (d = 0; d < 16; d = d + 1) push_wr(32'h0000_7300 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
      tick(120);
      if (n_aw != n_b) fail("writes did not complete while R was stalled");
      k_rready_pct = 100;
      wait_idle(500);
      // simultaneous arrival from idle: the direction served last loses the tie
      for (d = 0; d < 24; d = d + 1) begin
        push_wr(32'h0000_7400 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
        wait_idle(300);
        first_apb_seen = 0;
        push_wr(32'h0000_7500 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
        push_rd(32'h0000_7600 + 4 * d, 3'(d), 0);
        wait_idle(300);
        if (!first_apb_seen || first_apb_write) fail("read did not win the tie after a write");
        // last served is now the write -> a lone read flips it back
        push_rd(32'h0000_7700 + 4 * d, 3'(d), 0);
        wait_idle(300);
        first_apb_seen = 0;
        push_wr(32'h0000_7800 + 4 * d, rt32(), 4'hF, 3'(d), 0, 0);
        push_rd(32'h0000_7900 + 4 * d, 3'(d), 0);
        wait_idle(300);
        if (!first_apb_seen || !first_apb_write) fail("write did not win the tie after a read");
      end
      require_cov(cov_tie_w > 20 && cov_tie_r > 20, "both arbitration outcomes with both sides pending");
    end
  endtask

  // AC-36: every wait length, with stalled responses and held payloads.
  task automatic test_directed_wait;
    int wt, i;
    begin
      for (wt = 0; wt <= 15; wt = wt + 1) begin
        k_wait_min = wt; k_wait_max = wt;
        k_bready_pct = 100; k_rready_pct = 100;
        push_wr(32'h0000_0800 + 4 * wt, rt32(), 4'hF, 3'(wt), 0, 0);
        push_rd(32'h0000_0900 + 4 * wt, 3'(wt), 0);
        wait_idle(300);
        // requests arriving while the other direction is waiting on the slave
        push_rd(32'h0000_0A00 + 4 * wt, 3'(wt), 0);
        push_wr(32'h0000_0B00 + 4 * wt, rt32(), 4'h5, 3'(wt), 2, 3);
        push_rd(32'h0000_0C00 + 4 * wt, 3'(wt), 4);
        push_wr(32'h0000_0D00 + 4 * wt, rt32(), 4'hA, 3'(wt), 1, 0);
        wait_idle(600);
        // long response stalls
        k_bready_pct = 0; k_rready_pct = 0;
        push_wr(32'h0000_0E00 + 4 * wt, rt32(), 4'hF, 3'(wt), 0, 0);
        push_rd(32'h0000_0F00 + 4 * wt, 3'(wt), 0);
        push_wr(32'h0000_0E40 + 4 * wt, rt32(), 4'hF, 3'(wt), 0, 0);
        push_rd(32'h0000_0F40 + 4 * wt, 3'(wt), 0);
        tick(60 + wt);
        if (!BVALID || !RVALID) fail("responses not pending under full backpressure");
        if (n_apb_w + n_apb_r != 10 * wt + 8)
          fail("a second transaction of a direction ran while its response was stalled");
        k_bready_pct = 100; k_rready_pct = 100;
        wait_idle(600);
      end
      for (i = 0; i < 16; i = i + 1) require_cov(cov_wait[i] >= 6, "every APB wait length 0..15");
      require_cov(cov_b_stall > 500 && cov_r_stall > 500, "long B/R stalls");
    end
  endtask

  // helper for reset scenarios: wait (bounded) for a DUT-visible condition
  task automatic wait_for(input int which, input int max_cycles);
    int cnt;
    bit hit;
    begin
      cnt = 0; hit = 0;
      while (!hit) begin
        @(negedge clk);
        case (which)
          0: hit = PSEL && !PENABLE;                 // SETUP
          1: hit = PSEL && PENABLE;                  // ACCESS
          2: hit = BVALID;
          3: hit = RVALID;
          4: hit = !AWREADY && WREADY;               // isolated AW
          5: hit = AWREADY && !WREADY;               // isolated W
          6: hit = !ARREADY;
          7: hit = PSEL && !PENABLE && PWRITE;
          8: hit = PSEL && !PENABLE && !PWRITE;
          9: hit = PSEL && PENABLE && PWRITE;
          10: hit = PSEL && PENABLE && !PWRITE;
          11: hit = BVALID && RVALID;
          default: hit = 1;
        endcase
        cnt = cnt + 1;
        if (cnt > max_cycles) fail($sformatf("wait_for(%0d) timeout", which));
      end
    end
  endtask

  task automatic sanity_after_reset;
    begin
      // Queues were flushed by reset: anything that shows up on APB or on
      // B/R before these new requests would be flagged as a ghost.
      tick(1 + rt(4));
      if (PSEL || BVALID || RVALID) fail("activity after reset without a new request");
      push_wr(32'h0000_0A50 + 4 * rt(8), rt32(), 4'hF, 3'(rt(8)), 0, 0);
      push_rd(32'h0000_0B50 + 4 * rt(8), 3'(rt(8)), 0);
      wait_idle(400);
      if (!first_apb_write) fail("write preference not restored by reset");
    end
  endtask

  // AC-37: asynchronous reset in every interesting state.
  task automatic test_directed_reset;
    int off, wd, v, n0, n1, n2;
    begin
      for (v = 0; v < 16; v = v + 1) begin
        off = (v % 8 < 4) ? (1 + v % 4) : (6 + v % 4);   // before / after a clock edge
        wd  = (v < 8) ? (1 + v % 3) : (11 + 7 * (v % 4)); // inside a cycle / across edges
        k_wait_min = 6; k_wait_max = 12;

        // isolated buffered AW; afterwards a lone W must not form a write
        push_aw(32'h0000_0500, 3'b111, 0);
        wait_for(4, 20);
        apply_reset(off, wd);
        n0 = n_apb_w; n1 = n_b;
        push_w(32'hFEED_0000 + v, 4'hF, 0);
        tick(30);
        if (n_apb_w != n0 || n_b != n1 || PSEL || BVALID) fail("pre-reset AW resurrected");
        push_aw(32'h0000_0504, 3'b001, 0);     // the new AW pairs with the post-reset W
        wait_idle(300);
        if (n_apb_w != n0 + 1) fail("post-reset write did not complete");

        // isolated buffered W; afterwards a lone AW must not form a write
        push_w(32'hBAD0_0000 + v, 4'hF, 0);
        wait_for(5, 20);
        apply_reset(off, wd);
        n0 = n_apb_w; n1 = n_b;
        push_aw(32'h0000_0508, 3'b010, 0);
        tick(30);
        if (n_apb_w != n0 || n_b != n1 || PSEL || BVALID) fail("pre-reset W resurrected");
        push_w(32'h600D_0000 + v, 4'h3, 0);
        wait_idle(300);
        if (n_apb_w != n0 + 1) fail("post-reset write did not complete");

        // buffered AR (accepted, not yet on APB)
        push_rd(32'h0000_0510, 3'b011, 0);
        wait_for(6, 20);
        apply_reset(1 + v % 4, wd);
        n2 = n_apb_r;
        tick(30);
        if (n_apb_r != n2 || PSEL || RVALID) fail("pre-reset AR resurrected");
        sanity_after_reset();

        // write in SETUP
        push_wr(32'h0000_0520, rt32(), 4'hF, 3'b100, 0, 0);
        wait_for(7, 20);
        apply_reset(1 + v % 4, wd);
        n0 = n_apb_w; n1 = n_b;
        tick(30);
        if (n_apb_w != n0 || n_b != n1 || PSEL || BVALID) fail("write resumed after reset in SETUP");
        sanity_after_reset();

        // read in SETUP
        push_rd(32'h0000_0524, 3'b101, 0);
        wait_for(8, 20);
        apply_reset(1 + v % 4, wd);
        n0 = n_apb_r; n1 = n_r;
        tick(30);
        if (n_apb_r != n0 || n_r != n1 || PSEL || RVALID) fail("read resumed after reset in SETUP");
        sanity_after_reset();

        // write in ACCESS (waiting on PREADY)
        push_wr(32'h0000_0528, rt32(), 4'hF, 3'b110, 0, 0);
        push_rd(32'h0000_052C, 3'b110, 0);      // a read queued behind it
        wait_for(9, 20);
        tick(v % 5);
        apply_reset(off, wd);
        n0 = n_apb_w + n_apb_r; n1 = n_b + n_r;
        tick(40);
        if (n_apb_w + n_apb_r != n0 || n_b + n_r != n1 || PSEL || BVALID || RVALID)
          fail("transaction resumed after reset in write ACCESS");
        sanity_after_reset();

        // read in ACCESS
        push_rd(32'h0000_0530, 3'b001, 0);
        wait_for(10, 20);
        tick(v % 5);
        apply_reset(off, wd);
        n0 = n_apb_r; n1 = n_r;
        tick(40);
        if (n_apb_r != n0 || n_r != n1 || PSEL || RVALID) fail("read resumed after reset in ACCESS");
        sanity_after_reset();

        // reset exactly around the committing ACCESS cycle
        k_wait_min = 2; k_wait_max = 2;
        push_wr(32'h0000_0534, rt32(), 4'hF, 3'b001, 0, 0);
        wait_for(9, 20);
        tick(2);                                // now in the PREADY cycle
        apply_reset(off, wd);
        n1 = n_b;
        tick(30);
        if (n_b != n1 || BVALID || PSEL) fail("ghost B after reset in the committing cycle");
        sanity_after_reset();
        k_wait_min = 0; k_wait_max = 3;

        // stalled B and stalled R responses
        k_bready_pct = 0; k_rready_pct = 0;
        push_wr(32'h0000_0540, rt32(), 4'hF, 3'b000, 0, 0);
        push_rd(32'h0000_0544, 3'b000, 0);
        push_wr(32'h0000_0548, rt32(), 4'hF, 3'b000, 0, 0);   // parked behind the stalled B
        push_rd(32'h0000_054C, 3'b000, 0);
        wait_for(11, 80);
        tick(1 + v % 4);
        apply_reset(off, wd);
        k_bready_pct = 100; k_rready_pct = 100;
        n0 = n_b + n_r; n1 = n_apb_w + n_apb_r;
        tick(40);
        if (n_b + n_r != n0 || n_apb_w + n_apb_r != n1 || BVALID || RVALID || PSEL)
          fail("stalled response or parked request survived reset");
        sanity_after_reset();

        // stalled DECERR / zero-strobe responses (no APB involved)
        k_bready_pct = 0; k_rready_pct = 0;
        push_wr(32'h0003_0000, rt32(), 4'hF, 3'b000, 0, 0);
        push_rd(32'h0000_0003, 3'b000, 0);
        wait_for(11, 80);
        apply_reset(off, wd);
        k_bready_pct = 100; k_rready_pct = 100;
        tick(20);
        if (BVALID || RVALID) fail("stalled DECERR response survived reset");
        sanity_after_reset();

        // master keeps VALID high through a reset: nothing may be accepted
        // while rst_n is low, and the requests complete normally afterwards.
        k_hold_in_reset = 1;
        n0 = n_aw + n_w + n_ar;
        push_wr(32'h0000_0560, rt32(), 4'hF, 3'b011, 0, 0);
        push_rd(32'h0000_0564, 3'b100, 0);
        rst_n = 1'b0;                            // asserted at a falling clock edge
        n_resets = n_resets + 1;
        tick(4);
        if (!AWVALID || !WVALID || !ARVALID) fail("internal: hold-in-reset stimulus");
        if (n_aw + n_w + n_ar != n0) fail("request accepted during reset");
        #(off) rst_n = 1'b1;
        @(negedge clk);
        k_hold_in_reset = 0;
        wait_idle(300);
        if (n_aw + n_w + n_ar != n0 + 3) fail("held requests not accepted after reset");
        if (!first_apb_write) fail("write preference not applied to requests held through reset");
      end
      require_cov(cov_rst_setup >= 32 && cov_rst_access >= 32, "reset during SETUP and ACCESS");
      require_cov(cov_rst_b >= 16 && cov_rst_r >= 16, "reset with stalled B and R");
      require_cov(cov_rst_aw_only >= 16 && cov_rst_w_only >= 16 && cov_rst_ar >= 16,
                  "reset with isolated buffered AW / W / AR");
    end
  endtask

  // Randomized regression.  profile selects the knob envelope.
  task automatic test_random(input int profile, input int batches, input bit with_reset);
    int b, nw, nr;
    begin
      for (b = 0; b < batches; b = b + 1) begin
        set_defaults();
        case (profile)
          0: begin end                                        // everything as fast as possible
          1: begin                                            // general mix
            gap_aw_max = 3; gap_w_max = 3; gap_ar_max = 3;
            k_bready_pct = 50; k_rready_pct = 50;
            k_wait_max = 15; k_slverr_pct = 20;
          end
          2: begin                                            // heavy response backpressure
            gap_aw_max = 1; gap_w_max = 1; gap_ar_max = 1;
            k_bready_pct = 8; k_rready_pct = 8;
            k_wait_max = 3; k_slverr_pct = 30;
          end
          3: begin                                            // slow slave
            gap_aw_max = 8; gap_w_max = 8; gap_ar_max = 8;
            k_bready_pct = 80; k_rready_pct = 80;
            k_wait_min = 8; k_wait_max = 15; k_slverr_pct = 15;
          end
          4: begin                                            // AW lags W
            gap_aw_max = 12; gap_w_max = 0; gap_ar_max = 2;
            k_bready_pct = 70; k_rready_pct = 70;
            k_wait_max = 4; k_slverr_pct = 10;
          end
          5: begin                                            // W lags AW
            gap_aw_max = 0; gap_w_max = 12; gap_ar_max = 2;
            k_bready_pct = 70; k_rready_pct = 70;
            k_wait_max = 4; k_slverr_pct = 10;
          end
          default: begin                                      // knobs drawn per batch
            gap_aw_max = rt(3) == 0 ? 0 : rt(10);
            gap_w_max  = rt(3) == 0 ? 0 : rt(10);
            gap_ar_max = rt(3) == 0 ? 0 : rt(10);
            k_bready_pct = rt(4) == 0 ? 100 : 5 + rt(96);
            k_rready_pct = rt(4) == 0 ? 100 : 5 + rt(96);
            k_wait_max = rt(4) == 0 ? 0 : rt(16);
            k_wait_min = rt(4) == 0 ? rt(k_wait_max + 1) : 0;
            k_slverr_pct = rt(3) == 0 ? 0 : rt(60);
            pct_bad_addr = rt(50);
            pct_zero_strb = rt(30);
          end
        endcase
        nw = 20 + rt(60); nr = 20 + rt(60);
        if (profile >= 6 && rt(5) == 0) nw = 0;       // read-only batch
        else if (profile >= 6 && rt(5) == 0) nr = 0;  // write-only batch
        push_random(nw, nr);
        if (with_reset) begin
          tick(rt(250));
          apply_reset(1 + rt(9), 1 + rt(28));
          if (rt(2) == 0) begin
            // new traffic immediately after release
            push_random(10 + rt(20), 10 + rt(20));
          end
        end
        wait_idle(200000);
      end
    end
  endtask

  task automatic report;
    int i;
    begin
      $display("STATS aw=%0d w=%0d ar=%0d b=%0d r=%0d apb_w=%0d apb_r=%0d resets=%0d",
               n_aw, n_w, n_ar, n_b, n_r, n_apb_w, n_apb_r, n_resets);
      $display("COV order: aw_first=%0d w_first=%0d simultaneous=%0d", cov_aw_first,
               cov_w_first, cov_simul);
      $display("COV bresp: okay=%0d zero_strobe_okay=%0d slverr=%0d decerr=%0d", cov_b_okay,
               cov_b_zstrb, cov_b_slverr, cov_b_decerr);
      $display("COV rresp: okay=%0d slverr=%0d decerr=%0d", cov_r_okay, cov_r_slverr,
               cov_r_decerr);
      $write("COV apb_wait:");
      for (i = 0; i < 16; i = i + 1) $write(" %0d", cov_wait[i]);
      $write("\n");
      $display("COV stalls: b=%0d r=%0d  arbitration ties: write_won=%0d read_won=%0d",
               cov_b_stall, cov_r_stall, cov_tie_w, cov_tie_r);
      $display("COV overlap: w_buffered_during_read=%0d ar_buffered_during_write=%0d",
               cov_w_during_rd, cov_ar_during_wr);
      $display("COV reset: idle=%0d setup=%0d access=%0d b=%0d r=%0d aw_only=%0d w_only=%0d ar=%0d",
               cov_rst_idle, cov_rst_setup, cov_rst_access, cov_rst_b, cov_rst_r,
               cov_rst_aw_only, cov_rst_w_only, cov_rst_ar);
    end
  endtask

  initial begin
    int i;
    errors = 0;
    seed = 1;
    testname = "directed_basic";
    void'($value$plusargs("SEED=%d", seed));
    void'($value$plusargs("TEST=%s", testname));
    scale = 1;
    void'($value$plusargs("SCALE=%d", scale));
    if (scale < 1) scale = 1;
    rs_m = 32'h9E37_79B9 ^ (32'(seed) * 32'd2654435761);
    rs_t = 32'h7F4A_7C15 ^ (32'(seed) * 32'd40503);
    if (rs_m == 0) rs_m = 32'h1;
    if (rs_t == 0) rs_t = 32'h2;
    repeat (8) begin rs_m = xs32(rs_m); rs_t = xs32(rs_t); end

    n_aw = 0; n_w = 0; n_ar = 0; n_b = 0; n_r = 0; n_apb_w = 0; n_apb_r = 0; n_resets = 0;
    cov_aw_first = 0; cov_w_first = 0; cov_simul = 0;
    cov_b_okay = 0; cov_b_slverr = 0; cov_b_decerr = 0; cov_b_zstrb = 0;
    cov_r_okay = 0; cov_r_slverr = 0; cov_r_decerr = 0;
    for (i = 0; i < 16; i = i + 1) begin cov_wait[i] = 0; cov_strb[i] = 0; end
    for (i = 0; i < 8; i = i + 1) begin cov_prot_w[i] = 0; cov_prot_r[i] = 0; end
    cov_b_stall = 0; cov_r_stall = 0; cov_tie_w = 0; cov_tie_r = 0;
    cov_rst_idle = 0; cov_rst_setup = 0; cov_rst_access = 0; cov_rst_b = 0; cov_rst_r = 0;
    cov_rst_aw_only = 0; cov_rst_w_only = 0; cov_rst_ar = 0;
    cov_w_during_rd = 0; cov_ar_during_wr = 0;
    aw_have = 0; w_have = 0; ar_have = 0; aw_gap = 0; w_gap = 0; ar_gap = 0;
    set_defaults();

    rst_n = 1'b0;
    AWADDR = 0; AWPROT = 0; AWVALID = 0; WDATA = 0; WSTRB = 0; WVALID = 0; BREADY = 0;
    ARADDR = 0; ARPROT = 0; ARVALID = 0; RREADY = 0; PRDATA = 0; PREADY = 0; PSLVERR = 0;
    flush_all();
    tick(3);
    #2 rst_n = 1'b1;
    @(negedge clk);
    // nothing may happen spontaneously out of reset
    tick(5);
    if (PSEL || PENABLE || BVALID || RVALID) fail("activity out of reset without any request");
    if (!AWREADY || !WREADY || !ARREADY) fail("bridge not ready for requests after reset");

    if      (testname == "directed_basic")   test_directed_basic();
    else if (testname == "directed_order")   test_directed_order();
    else if (testname == "directed_wait")    test_directed_wait();
    else if (testname == "directed_reset")   test_directed_reset();
    else if (testname == "random_fast")      test_random(0, 40 * scale, 0);
    else if (testname == "random_mixed")     test_random(1, 40 * scale, 0);
    else if (testname == "random_backpressure") test_random(2, 30 * scale, 0);
    else if (testname == "random_slow_slave") test_random(3, 20 * scale, 0);
    else if (testname == "random_aw_lag")    test_random(4, 30 * scale, 0);
    else if (testname == "random_w_lag")     test_random(5, 30 * scale, 0);
    else if (testname == "random_knobs")     test_random(6, 60 * scale, 0);
    else if (testname == "random_reset")     test_random(6, 120 * scale, 1);
    else fail({"unknown test ", testname});

    wait_idle(200000);
    tick(20);
    if (!tb_idle()) fail("not idle at end of test");

    // per-test coverage goals for the randomized profiles
    // Only goals with a negligible miss probability are enforced here (the
    // per-batch-randomized profiles are report-only), so that a coverage goal
    // can never turn an arbitrary seed into a spurious failure.
    if (testname == "random_mixed") begin
      for (i = 0; i < 16; i = i + 1) require_cov(cov_wait[i] != 0, "every APB wait length");
      require_cov(cov_aw_first != 0 && cov_w_first != 0 && cov_simul != 0, "all AW/W orders");
      require_cov(cov_b_okay != 0 && cov_b_slverr != 0 && cov_b_decerr != 0 && cov_b_zstrb != 0,
                  "all write response kinds");
      require_cov(cov_r_okay != 0 && cov_r_slverr != 0 && cov_r_decerr != 0,
                  "all read response kinds");
      require_cov(cov_tie_w != 0 && cov_tie_r != 0, "both arbitration outcomes");
      require_cov(cov_b_stall != 0 && cov_r_stall != 0, "B and R stalls");
      require_cov(cov_w_during_rd != 0 && cov_ar_during_wr != 0, "requests buffered during the other direction");
    end
    if (testname == "random_reset") begin
      require_cov(cov_rst_setup != 0 && cov_rst_access != 0 && cov_rst_idle != 0, "random reset APB phases");
      require_cov(cov_rst_b != 0 && cov_rst_r != 0, "random reset with pending responses");
      require_cov(cov_rst_ar != 0, "random reset with a buffered request");
    end

    report();
    if (errors == 0) $display("TEST_PASS %0s seed=%0d", testname, seed);
    else $display("TEST_FAIL %0s seed=%0d", testname, seed);
    $finish;
  end

  // global simulation-time guard
  initial begin
    #2_000_000_000;
    fail("global timeout");
  end

endmodule
