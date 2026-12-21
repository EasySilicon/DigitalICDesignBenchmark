// -----------------------------------------------------------------------------
// Self-checking testbench for asynchronous_fifo (T05).
//
// Independent scoreboard: appends on write handshakes (sampled at wr_clk rising
// edges), pops on read handshakes (sampled at rd_clk rising edges).
//
// Time unit is 100 fs.  Every clock edge falls on a multiple of 10 units (1 ps)
// and every asynchronous reset event on (multiple of 10) + 5, so reset events
// never race with a clock edge and are never clock-aligned.
//
// Plusargs: +TEST=<name> +SEED=<int> +NTX=<transactions for random tests>
// -----------------------------------------------------------------------------
`timescale 100fs/100fs

module tb_async_fifo #(
  parameter int WIDTH = 8,
  parameter int DEPTH = 8,
  // Minimum number of destination-clock edges between a handshake in one
  // domain and the first edge at which the other domain may be seen acting on
  // it.  3 = bare specification (two synchroniser stages, then sampled);
  // 4 = this design (two synchroniser stages + registered flag, then sampled).
  parameter int MIN_EDGES = 4
);

  // --------------------------------------------------------------------------
  // DUT
  // --------------------------------------------------------------------------
  logic             wr_clk   = 1'b0;
  logic             rd_clk   = 1'b0;
  logic             wr_rst_n = 1'b0;
  logic             rd_rst_n = 1'b0;
  logic             wr_valid = 1'b0;
  logic [WIDTH-1:0] wr_data  = '0;
  logic             rd_ready = 1'b0;
  wire              wr_ready;
  wire              rd_valid;
  wire  [WIDTH-1:0] rd_data;

`ifdef TB_GATE          // parameter-less synthesised netlist (gate-level simulation)
  asynchronous_fifo dut (
`else
  asynchronous_fifo #(.WIDTH(WIDTH), .DEPTH(DEPTH)) dut (
`endif
    .wr_clk(wr_clk), .wr_rst_n(wr_rst_n), .wr_valid(wr_valid),
    .wr_ready(wr_ready), .wr_data(wr_data),
    .rd_clk(rd_clk), .rd_rst_n(rd_rst_n), .rd_valid(rd_valid),
    .rd_ready(rd_ready), .rd_data(rd_data)
  );

  // --------------------------------------------------------------------------
  // Deterministic, simulator-independent RNG streams (xorshift32)
  // --------------------------------------------------------------------------
  int unsigned rng_w, rng_r, rng_c, rng_m;   // write, read, clock, main streams

  function automatic int unsigned xs(input int unsigned s);
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    return s;
  endfunction
  function automatic int unsigned rnd_m();
    rng_m = xs(rng_m); return rng_m;
  endfunction
  function automatic int rnd_range(input int lo, input int hi); // inclusive
    return lo + int'(rnd_m() % (hi - lo + 1));
  endfunction

  // --------------------------------------------------------------------------
  // Failure handling
  // --------------------------------------------------------------------------
  string test_name = "directed";
  int    seed      = 1;
  int    n_errors  = 0;

  task automatic fail(input string msg);
    n_errors++;
    $display("TB_FAIL test=%s W=%0d D=%0d seed=%0d t=%0t : %s",
             test_name, WIDTH, DEPTH, seed, $time, msg);
    $fatal(1, "TB_FAIL %s", msg);
  endtask

  // --------------------------------------------------------------------------
  // Clock generation: independent periods (ps), slow drift, phase offsets
  // --------------------------------------------------------------------------
  int  wr_per_ps = 1000, rd_per_ps = 1000;   // nominal periods
  int  wr_dr = 0, rd_dr = 0;                 // slow drift (ps)
  int  drift_pct = 3;                        // drift band, +/- percent
  int  wr_phase_ps = 0, rd_phase_ps = 0;     // start phases
  int  wr_stretch_ps = 0, rd_stretch_ps = 0; // one-shot phase jumps
  bit  clk_go = 1'b0;
  int  wr_cyc = 0, rd_cyc = 0;
  int  wp, rp, wlim, rlim;
  int unsigned wrv, rrv;

  initial begin
    wait (clk_go);
    #(wr_phase_ps * 10);
    forever begin
      wp = wr_per_ps + wr_dr;
      wr_clk = 1'b1; #((wp / 2) * 10);
      wr_clk = 1'b0; #((wp - wp / 2) * 10);
      if (wr_stretch_ps > 0) begin #(wr_stretch_ps * 10); wr_stretch_ps = 0; end
      wr_cyc++;
      if ((wr_cyc & 7) == 0) begin
        rng_c = xs(rng_c); wrv = rng_c % 3;
        wlim = (wr_per_ps * drift_pct) / 100;
        if (wrv == 0 && wr_dr <  wlim) wr_dr++;
        if (wrv == 1 && wr_dr > -wlim) wr_dr--;
        if (wr_dr > wlim) wr_dr = wlim;
        if (wr_dr < -wlim) wr_dr = -wlim;
      end
    end
  end

  initial begin
    wait (clk_go);
    #(rd_phase_ps * 10);
    forever begin
      rp = rd_per_ps + rd_dr;
      rd_clk = 1'b1; #((rp / 2) * 10);
      rd_clk = 1'b0; #((rp - rp / 2) * 10);
      if (rd_stretch_ps > 0) begin #(rd_stretch_ps * 10); rd_stretch_ps = 0; end
      rd_cyc++;
      if ((rd_cyc & 7) == 0) begin
        rng_c = xs(rng_c); rrv = rng_c % 3;
        rlim = (rd_per_ps * drift_pct) / 100;
        if (rrv == 0 && rd_dr <  rlim) rd_dr++;
        if (rrv == 1 && rd_dr > -rlim) rd_dr--;
        if (rd_dr > rlim) rd_dr = rlim;
        if (rd_dr < -rlim) rd_dr = -rlim;
      end
    end
  end

  function automatic int gcd(input int a, input int b);
    int t;
    while (b != 0) begin t = a % b; a = b; b = t; end
    return a;
  endfunction

  task automatic set_clocks(input int wper, input int rper);
    if (gcd(wper, rper) != 1)
      fail($sformatf("clock periods %0d/%0d ps are not coprime", wper, rper));
    wr_per_ps = wper; rd_per_ps = rper; wr_dr = 0; rd_dr = 0;
  endtask

  // --------------------------------------------------------------------------
  // Scoreboard state
  // --------------------------------------------------------------------------
  logic [WIDTH-1:0] exp_q   [$];   // expected data, oldest first
  longint           stamp_q [$];   // rd-edge count when each item was written
  longint           rdst_q  [$];   // wr-edge count of reads not yet "synchronised"
  longint wr_edges = 0, rd_edges = 0;          // live (out of reset) edges
  longint n_wr = 0, n_rd = 0, n_rd_synced = 0; // since last reset
  longint tot_wr = 0, tot_rd = 0;              // whole test
  longint cov_full = 0, cov_empty = 0, cov_maxocc = 0, cov_stall = 0;
  longint cov_resets = 0, cov_b2b = 0;
  int     head_wait = 0, max_head_wait = 0;
  bit               stall_prev = 1'b0;
  logic [WIDTH-1:0] stall_data = '0;
  longint           idle_edges = 0;            // watchdog

  // --------------------------------------------------------------------------
  // Stimulus control
  // --------------------------------------------------------------------------
  longint wr_budget   = 0;      // remaining writes the source may still offer
  int     wr_prob     = 0;      // 0..256
  int     rd_prob     = 0;      // 0..256
  bit     wr_hold     = 1'b1;   // keep wr_valid/wr_data until accepted
  bit     data_random = 1'b0;   // random payload instead of sequence IDs
  int unsigned seq_id = 0;
  logic [WIDTH-1:0] nxt;
  bit     wacc, v;

  function automatic logic [WIDTH-1:0] rand_data();
    logic [63:0] x;
    rng_w = xs(rng_w); x[31:0]  = rng_w;
    rng_w = xs(rng_w); x[63:32] = rng_w;
    return x[WIDTH-1:0];
  endfunction

  // --------------------------------------------------------------------------
  // Write-domain monitor + driver
  // --------------------------------------------------------------------------
`ifndef TB_NO_WHITEBOX
  logic [$clog2(DEPTH):0] wg_prev = '0, rg_prev = '0;
  function automatic logic [$clog2(DEPTH):0] gray_of(input longint n);
    logic [$clog2(DEPTH):0] b;
    b = n[$clog2(DEPTH):0];
    return b ^ (b >> 1);
  endfunction
`endif
  bit racc;

  always @(posedge wr_clk) begin
    wacc = 1'b0;
    if (wr_rst_n) begin
      wr_edges++;
      while (rdst_q.size() > 0 && (wr_edges - rdst_q[0]) >= MIN_EDGES) begin
        void'(rdst_q.pop_front());
        n_rd_synced++;
      end
      if (wr_ready === 1'bx) fail("wr_ready is X out of reset");
      if (wr_valid && wr_ready) begin
        wacc = 1'b1;
        if (exp_q.size() >= DEPTH)
          fail($sformatf("overflow: write accepted with %0d items stored", exp_q.size()));
        if ((n_wr - n_rd_synced) >= DEPTH)
          fail("write accepted before the freeing read could pass the wr-domain synchroniser");
        exp_q.push_back(wr_data);
        stamp_q.push_back(rd_edges);
        n_wr++; tot_wr++;
        if (exp_q.size() > cov_maxocc) cov_maxocc = exp_q.size();
        if (wr_budget > 0) wr_budget--;
      end
      if (wr_valid && !wr_ready) cov_full++;
`ifndef TB_NO_WHITEBOX
      if (!$onehot0(dut.wr_gray ^ wg_prev))
        fail("write pointer changed by more than one bit (not Gray)");
      wg_prev = dut.wr_gray;
      // pointer value before this edge = Gray(number of writes accepted before it)
      if (dut.wr_gray !== gray_of(n_wr - (wacc ? 1 : 0)))
        fail("write pointer is not the reflected Gray code of the write count");
`endif
    end
`ifndef TB_NO_WHITEBOX
    else wg_prev = '0;
`endif
    // ---- drive (non-blocking: changes just after the edge) ----
    if (!(wr_hold && wr_valid && !wacc)) begin
      rng_w = xs(rng_w);
      v = (wr_budget > 0) && (int'(rng_w[15:8]) < wr_prob);
      nxt = rand_data();
      if (v && !data_random) begin nxt = WIDTH'(seq_id); end
      if (v) seq_id++;
      wr_valid <= v;
      wr_data  <= nxt;       // junk payload when not valid
    end
  end

  // --------------------------------------------------------------------------
  // Read-domain monitor + driver
  // --------------------------------------------------------------------------
  always @(posedge rd_clk) begin
    racc = 1'b0;
    if (rd_rst_n) begin
      rd_edges++;
      idle_edges++;
      if (rd_valid === 1'bx) fail("rd_valid is X out of reset");
      if (stall_prev) begin
        cov_stall++;
        if (rd_valid !== 1'b1)       fail("rd_valid dropped during read stall");
        if (rd_data  !== stall_data) fail("rd_data changed during read stall");
      end
      if (rd_valid) begin
        if (exp_q.size() == 0) begin
          fail("rd_valid asserted while model is empty (empty read / stale item)");
        end else begin
          if ((rd_edges - stamp_q[0]) < MIN_EDGES)
            fail("rd_valid asserted before the write could pass the rd-domain synchroniser");
          if (rd_data !== exp_q[0])
            fail($sformatf("data mismatch: expected %h got %h (item %0d)",
                           exp_q[0], rd_data, tot_rd));
          if (rd_ready) begin
            void'(exp_q.pop_front());
            void'(stamp_q.pop_front());
            rdst_q.push_back(wr_edges);
            n_rd++; tot_rd++;
            racc = 1'b1;
            idle_edges = 0;
            if (stall_prev == 1'b0 && head_wait == 0) cov_b2b++;
          end
        end
        head_wait = 0;
      end else begin
        if (exp_q.size() > 0) begin
          head_wait++;
          if (head_wait > max_head_wait) max_head_wait = head_wait;
          if (head_wait > 200)
            fail("stored item not visible within 200 read clocks");
        end else head_wait = 0;
        if (rd_ready) cov_empty++;
      end
      stall_prev = (rd_valid === 1'b1) && !rd_ready;
      stall_data = rd_data;
`ifndef TB_NO_WHITEBOX
      if (!$onehot0(dut.rd_gray ^ rg_prev))
        fail("read pointer changed by more than one bit (not Gray)");
      rg_prev = dut.rd_gray;
      if (dut.rd_gray !== gray_of(n_rd - (racc ? 1 : 0)))
        fail("read pointer is not the reflected Gray code of the read count");
`endif
    end else begin
      stall_prev = 1'b0;
      head_wait  = 0;
`ifndef TB_NO_WHITEBOX
      rg_prev = '0;
`endif
    end
    rng_r = xs(rng_r);
    rd_ready <= (int'(rng_r[15:8]) < rd_prob);
  end

  // Outputs must not move at all (even between clock edges) during a stall.
  always @(rd_valid or rd_data) begin
    if (stall_prev && rd_rst_n === 1'b1)
      fail($sformatf("rd_valid/rd_data moved between clock edges during a read stall (rd_valid=%b rd_data=%h, stalled data %h)",
                     rd_valid, rd_data, stall_data));
  end

  // Watchdog: no read progress for a very long time while work is pending.
  always @(posedge rd_clk) begin
    if (idle_edges > 400000) fail("watchdog: no read progress");
  end
  initial begin
    #(64'd10 * 64'd1000 * 64'd1000 * 64'd1000 * 64'd50);   // 50 s of sim time
    fail("global simulation timeout");
  end

  // --------------------------------------------------------------------------
  // Reset helpers
  // --------------------------------------------------------------------------
  // Move to a point that is exactly half a picosecond away from any clock edge.
  task automatic off_edge(input int delay_ps);
    longint m;
    #(delay_ps * 10);
    m = $time % 10;
    if (m != 5) #((15 - m) % 10);
  endtask

  task automatic flush_model();
    exp_q.delete(); stamp_q.delete(); rdst_q.delete();
    n_wr = 0; n_rd = 0; n_rd_synced = 0;
    stall_prev = 1'b0; head_wait = 0; idle_edges = 0;
  endtask

  task automatic check_wr_reset_state(input string what);
    if (wr_ready !== 1'b1) fail({what, ": wr_ready not 1 (write domain not cleared)"});
`ifndef TB_NO_WHITEBOX
    if (dut.wr_gray !== '0 || dut.rd_gray_wsync1 !== '0 || dut.rd_gray_wsync2 !== '0 ||
        dut.full_q !== 1'b0)
      fail({what, ": write-domain pointer/synchroniser not cleared"});
`endif
  endtask

  task automatic check_rd_reset_state(input string what);
    if (rd_valid !== 1'b0) fail({what, ": rd_valid not 0 (read domain not cleared)"});
`ifndef TB_NO_WHITEBOX
    if (dut.rd_gray !== '0 || dut.wr_gray_rsync1 !== '0 || dut.wr_gray_rsync2 !== '0 ||
        dut.valid_q !== 1'b0)
      fail({what, ": read-domain pointer/synchroniser not cleared"});
`endif
  endtask

  // mode 0: release write first, 1: release read first, 2: (nearly) together
  // gap  : number of clocks of the still-reset domain between the two releases
  task automatic do_reset(input int mode, input int gap);
    int maxper;
    maxper = (wr_per_ps > rd_per_ps) ? wr_per_ps : rd_per_ps;
    off_edge(rnd_range(0, 2 * maxper));
    // asynchronous assertion of both resets, not aligned to either clock
    flush_model();
    wr_rst_n = 1'b0;
    rd_rst_n = 1'b0;
    cov_resets++;
    #1;                                   // 100 fs later: before any clock edge
    check_wr_reset_state("after async reset assertion");
    check_rd_reset_state("after async reset assertion");
    // hold for at least two local clocks of each domain
    repeat (2 + rnd_range(0, 2)) @(posedge wr_clk);
    repeat (2 + rnd_range(0, 2)) @(posedge rd_clk);
    check_wr_reset_state("while reset held");
    check_rd_reset_state("while reset held");
    case (mode)
      0: begin
        off_edge(rnd_range(0, maxper));
        wr_rst_n = 1'b1; #1;
        check_wr_reset_state("just after wr_rst_n release");
        repeat (gap) @(posedge rd_clk);
        check_rd_reset_state("rd domain still in reset");
        off_edge(rnd_range(0, maxper));
        rd_rst_n = 1'b1; #1;
        if (rd_valid !== 1'b0) fail("rd_valid changed on rd_rst_n release");
      end
      1: begin
        off_edge(rnd_range(0, maxper));
        rd_rst_n = 1'b1; #1;
        check_rd_reset_state("just after rd_rst_n release");
        repeat (gap) @(posedge wr_clk);
        check_wr_reset_state("wr domain still in reset");
        if (rd_valid !== 1'b0) fail("rd_valid asserted while write domain is in reset");
        off_edge(rnd_range(0, maxper));
        wr_rst_n = 1'b1; #1;
        check_wr_reset_state("just after wr_rst_n release");
      end
      default: begin
        off_edge(rnd_range(0, maxper));
        wr_rst_n = 1'b1;
        rd_rst_n = 1'b1; #1;
        check_wr_reset_state("just after joint release");
        check_rd_reset_state("just after joint release");
      end
    endcase
  endtask

  // --------------------------------------------------------------------------
  // Small helpers for the tests
  // --------------------------------------------------------------------------
  task automatic wait_wr(input int n); repeat (n) @(posedge wr_clk); endtask
  task automatic wait_rd(input int n); repeat (n) @(posedge rd_clk); endtask

  // stop the source, drain everything, verify the FIFO ends up empty
  task automatic drain_and_check();
    int guard;
    wr_hold = 1'b0; wr_prob = 0; wr_budget = 0;
    wait_wr(2);
    rd_prob = 256;
    guard = 0;
    while (exp_q.size() > 0) begin
      @(posedge rd_clk); guard++;
      if (guard > 5000) fail("drain timeout");
    end
    wait_rd(12);
    wait_wr(6);
    #1;
    if (exp_q.size() != 0) fail("model not empty after drain");
    if (rd_valid !== 1'b0) fail("rd_valid still asserted after drain");
    if (wr_ready !== 1'b1) fail("wr_ready not restored after drain");
    if (n_wr != n_rd) fail("accepted/delivered counts differ after drain");
    rd_prob = 0;
    wait_rd(2);
  endtask

  // fill completely with the reader stalled; AC-27 style checks
  task automatic fill_hold_drain(input int hold_rd_clocks);
    longint rd0;
    logic [WIDTH-1:0] head;
    rd_prob = 0; wait_rd(2);
    if (exp_q.size() != 0) fail("fill_hold_drain needs an empty FIFO");
    rd0 = tot_rd;
    wr_hold = 1'b1; wr_prob = 256; wr_budget = 4 * DEPTH;
    wait_wr(3 * DEPTH + 12);
    #1;
    if (exp_q.size() != DEPTH)
      fail($sformatf("capacity: accepted %0d items, expected exactly %0d", exp_q.size(), DEPTH));
    if (wr_ready !== 1'b0) fail("wr_ready high while full");
    head = exp_q[0];
    wait_rd(hold_rd_clocks);
    #1;
    if (rd_valid !== 1'b1) fail("rd_valid not asserted after filling and waiting");
    if (rd_data !== head)  fail("head item not stable on rd_data while stalled");
    if (exp_q.size() != DEPTH) fail("occupancy changed during stalled hold");
    if (wr_ready !== 1'b0) fail("wr_ready rose although nothing was read");
    if (tot_rd != rd0) fail("read handshake counted while rd_ready=0");
    drain_and_check();
  endtask

  // --------------------------------------------------------------------------
  // Directed test
  // --------------------------------------------------------------------------
  task automatic test_directed();
    int k, guard;
    set_clocks(1999, 2998);                   // ~2:3 (write faster)
    wr_phase_ps = 137; rd_phase_ps = 611;
    clk_go = 1'b1;
    // power-up: both resets asserted
    wait_wr(3); wait_rd(3);
    off_edge(100);
    check_wr_reset_state("power-up reset");
    check_rd_reset_state("power-up reset");
    wr_rst_n = 1'b1; #1; check_wr_reset_state("first wr release");
    off_edge(4000);
    rd_rst_n = 1'b1; #1; check_rd_reset_state("first rd release");
    flush_model();
    wait_rd(20);
    if (rd_valid !== 1'b0 || wr_ready !== 1'b1) fail("FIFO not empty/ready after reset");

    // single item, check that it becomes visible and is delivered once
    wr_hold = 1'b1; wr_prob = 256; wr_budget = 1;
    wait_rd(12);
    #1; if (rd_valid !== 1'b1) fail("single item not visible");
    wait_rd(30);                               // stall on purpose
    drain_and_check();
    if (tot_rd != 1) fail("single item not delivered exactly once");

    // AC-27: fill, hold rd_ready=0 for 200 read clocks, drain
    fill_hold_drain(200);
    fill_hold_drain(5);

    // every fill level, twice around the pointer range
    for (k = 1; k <= 3 * DEPTH; k++) begin
      rd_prob = 0;
      wr_hold = 1'b1; wr_prob = 256; wr_budget = ((k - 1) % DEPTH) + 1;
      guard = 0;
      while (wr_budget > 0) begin
        @(posedge wr_clk); guard++;
        if (guard > 200) fail("level fill timeout");
      end
      wait_rd(6);
      drain_and_check();
    end

    // streaming at full rate on both sides: full boundary (writer faster)
    data_random = 1'b1;
    wr_hold = 1'b1; wr_prob = 256; rd_prob = 256; wr_budget = 3000;
    while (wr_budget > 0) @(posedge wr_clk);
    drain_and_check();
    if (cov_full == 0) fail("directed: full boundary never exercised");
    // empty boundary (reader faster)
    set_clocks(2998, 1999);
    wr_hold = 1'b1; wr_prob = 256; rd_prob = 256; wr_budget = 3000;
    while (wr_budget > 0) @(posedge wr_clk);
    drain_and_check();
    if (cov_empty == 0) fail("directed: empty boundary never exercised");
    data_random = 1'b0;

    // ---- reset scenarios (AC-30) ----
    // (a) reset while completely full; write domain released first and refilled
    //     while the read domain is still held in reset
    rd_prob = 0; wr_hold = 1'b1; wr_prob = 256; wr_budget = 4 * DEPTH;
    wait_wr(3 * DEPTH + 12);
    if (exp_q.size() != DEPTH) fail("reset(a): FIFO not full before reset");
    wr_budget = 0; wr_hold = 1'b0; wr_prob = 0; wait_wr(2);
    wr_hold = 1'b1; wr_prob = 256; wr_budget = 4 * DEPTH;   // new items offered during/after reset
    do_reset(0, 3 * DEPTH + 20);
    wait_wr(3 * DEPTH + 12);
    if (exp_q.size() != DEPTH) fail("reset(a): refill after reset did not reach DEPTH");
    wait_rd(10);
    #1; if (rd_valid !== 1'b1) fail("reset(a): items written during rd reset not visible");
    drain_and_check();

    // (b) reset while partially full; read domain released first; nothing stale
    rd_prob = 0; wr_hold = 1'b1; wr_prob = 256; wr_budget = DEPTH - 3;
    wait_wr(DEPTH + 6); wait_rd(6);
    #1; if (rd_valid !== 1'b1) fail("reset(b): no visible item before reset");
    wr_budget = 0; wr_hold = 1'b0; wr_prob = 0; wait_wr(2);
    rd_prob = 256;                              // reader keeps asking through reset
    do_reset(1, 25);
    wait_rd(40);                                // scoreboard flags any stale rd_valid
    #1; if (rd_valid !== 1'b0) fail("reset(b): stale item after reset");
    wr_hold = 1'b1; wr_prob = 256; wr_budget = 2 * DEPTH + 1;
    while (wr_budget > 0) @(posedge wr_clk);
    drain_and_check();

    // (c) reset while empty, joint release
    do_reset(2, 0);
    wait_rd(20);
    #1; if (rd_valid !== 1'b0 || wr_ready !== 1'b1) fail("reset(c): not empty after reset");
    fill_hold_drain(200);

    // (d) resets in the middle of streaming traffic, all release orders,
    //     source keeps wr_valid asserted through reset
    for (k = 0; k < 24; k++) begin
      wr_hold = 1'b1; wr_prob = 200; rd_prob = (k % 4 == 3) ? 256 : 120;
      wr_budget = 100000;
      wait_wr(rnd_range(5, 120));
      do_reset(k % 3, rnd_range(0, 40));
      wait_wr(rnd_range(20, 200));
      drain_and_check();
    end
    fill_hold_drain(20);
  endtask

  // --------------------------------------------------------------------------
  // Randomised traffic
  // --------------------------------------------------------------------------
  function automatic int pick_prob();
    case (rnd_m() % 8)
      0, 1:    return 256;
      2:       return 0;
      3:       return 16;
      4:       return 64;
      5:       return 128;
      default: return 200;
    endcase
  endfunction

  // A table of pairwise-distinct primes (ps) used for dynamically chosen periods
  int primes [0:15] = '{ 997, 1009, 1013, 1499, 1511, 1999, 2003, 2503,
                         2999, 3001, 3989, 4999, 5003, 6007, 7919, 9973 };

  task automatic test_random(input int wper, input int rper, input longint ntx,
                             input int reset_every, input bit dynamic_clk);
    longint next_reset, next_clk;
    int     a, b, n;
    set_clocks(wper, rper);
    wr_phase_ps = rnd_range(0, wper - 1);
    rd_phase_ps = rnd_range(0, rper - 1);
    clk_go = 1'b1;
    wait_wr(3); wait_rd(3);
    off_edge(rnd_range(0, 3000));
    if (rnd_m() % 2 == 0) begin
      wr_rst_n = 1'b1; off_edge(rnd_range(0, 20000)); rd_rst_n = 1'b1;
    end else begin
      rd_rst_n = 1'b1; off_edge(rnd_range(0, 20000)); wr_rst_n = 1'b1;
    end
    flush_model();
    next_reset = (reset_every > 0) ? reset_every : 64'h7fff_ffff_ffff;
    next_clk   = 4000;
    while (tot_rd < ntx) begin
      // new traffic profile
      wr_prob     = pick_prob();
      rd_prob     = pick_prob();
      wr_hold     = (rnd_m() % 4 != 0);
      data_random = (rnd_m() % 2 == 0);
      wr_budget   = 64'd1 << 40;
      n = rnd_range(20, 1500);
      if (rnd_m() % 2 == 0) wait_wr(n); else wait_rd(n);
      // occasional explicit phase jump of one clock
      if (rnd_m() % 16 == 0) wr_stretch_ps = rnd_range(1, wr_per_ps);
      if (rnd_m() % 16 == 0) rd_stretch_ps = rnd_range(1, rd_per_ps);
      if (dynamic_clk && tot_rd >= next_clk) begin
        a = primes[rnd_m() % 16];
        b = primes[rnd_m() % 16];
        if (a == b) b = (a == 997) ? 1009 : 997;
        set_clocks(a, b);
        next_clk = tot_rd + rnd_range(1500, 6000);
      end
      if (tot_rd >= next_reset) begin
        if (rnd_m() % 4 == 0) begin wr_hold = 1'b0; wr_prob = 0; wr_budget = 0; end
        do_reset(int'(rnd_m() % 3), rnd_range(0, 3 * DEPTH + 8));
        next_reset = tot_rd + rnd_range(reset_every / 2, reset_every + reset_every / 2);
      end
    end
    drain_and_check();
    if (cov_full == 0)        fail("coverage: full condition never hit");
    if (cov_empty == 0)       fail("coverage: empty condition never hit");
    if (cov_maxocc != DEPTH)  fail("coverage: FIFO never reached DEPTH items");
    if (cov_stall == 0)       fail("coverage: read stall never exercised");
    if (reset_every > 0 && cov_resets == 0) fail("coverage: no mid-test reset");
  endtask

  // --------------------------------------------------------------------------
  // Main
  // --------------------------------------------------------------------------
  longint ntx = 100000;

  initial begin
    void'($value$plusargs("TEST=%s", test_name));
    void'($value$plusargs("SEED=%d", seed));
    void'($value$plusargs("NTX=%d", ntx));
    rng_w = 32'(seed) ^ 32'h1b873593; if (rng_w == 0) rng_w = 32'h1;
    rng_r = 32'(seed) ^ 32'hcc9e2d51; if (rng_r == 0) rng_r = 32'h2;
    rng_c = 32'(seed) ^ 32'h85ebca6b; if (rng_c == 0) rng_c = 32'h3;
    rng_m = 32'(seed) ^ 32'hc2b2ae35; if (rng_m == 0) rng_m = 32'h4;
    repeat (8) begin rng_w = xs(rng_w); rng_r = xs(rng_r); rng_c = xs(rng_c); rng_m = xs(rng_m); end

    if      (test_name == "directed")      test_directed();
    else if (test_name == "rand_2to3")     test_random(1999, 2998, ntx, 0, 1'b0);  // wr faster
    else if (test_name == "rand_3to2")     test_random(2998, 1999, ntx, 0, 1'b0);  // rd faster
    else if (test_name == "rand_3to5")     test_random(2999, 4998, ntx, 0, 1'b0);
    else if (test_name == "rand_5to3")     test_random(4998, 2999, ntx, 0, 1'b0);
    else if (test_name == "rand_near1")    test_random(2000, 2001, ntx, 0, 1'b0);  // drift crosses 1:1
    else if (test_name == "rand_fastwr")   test_random(1000, 7919, ntx, 0, 1'b0);
    else if (test_name == "rand_fastrd")   test_random(7919, 1000, ntx, 0, 1'b0);
    else if (test_name == "rand_dynamic")  test_random(1511, 2003, ntx, 9000, 1'b1);
    else if (test_name == "reset_stress")  test_random(1009, 1013, ntx, 400, 1'b1);
    else fail({"unknown test ", test_name});

    if (n_errors != 0) fail("errors recorded");
    $display("TB_PASS test=%s W=%0d D=%0d seed=%0d writes=%0d reads=%0d resets=%0d full_stalls=%0d empty_polls=%0d read_stalls=%0d max_occ=%0d max_visibility_wait=%0d rd_clocks",
             test_name, WIDTH, DEPTH, seed, tot_wr, tot_rd, cov_resets,
             cov_full, cov_empty, cov_stall, cov_maxocc, max_head_wait);
    $finish;
  end

endmodule
