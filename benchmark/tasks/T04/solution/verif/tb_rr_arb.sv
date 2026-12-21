// -----------------------------------------------------------------------------
// tb_rr_arb - self-checking testbench for round_robin_stream_arbiter (T04)
//
// Independently written (does not reuse the public smoke bench).  Contains
//   * a reference model ("oracle"): search origin + optional stalled selection,
//     both updated only by a clocked output handshake / stall, cleared by reset;
//   * a per-source sequence scoreboard driven by the DUT's *actual* handshakes
//     (in_ready on the source side, out_valid/out_ready/out_id on the sink
//     side), so loss, duplication and wrong routing are detected without
//     trusting the oracle;
//   * model-free protocol properties (one-hot ready, stall stability, fairness);
//   * directed tests for AC-21..AC-25 and reset, plus randomized regressions.
//
// Runs under Verilator (--binary --timing) and Icarus Verilog (-g2012).
// Plusargs: +SEED=<int>
// Output:   one "TEST_PASS <name>" / "TEST_FAIL <name>" line per test and a
//           final "TB_RESULT PASS|FAIL ..." line.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module tb_rr_arb #(
  parameter int N     = 4,
  parameter int WIDTH = 8
);
  localparam int IDW = $clog2(N);

  logic                    clk, rst_n;
  logic [N-1:0]            in_valid, in_ready;
  logic [N-1:0][WIDTH-1:0] in_data;
  logic                    out_valid, out_ready;
  logic [WIDTH-1:0]        out_data;
  logic [IDW-1:0]          out_id;

  round_robin_stream_arbiter #(.N(N), .WIDTH(WIDTH)) dut (
    .clk(clk), .rst_n(rst_n), .in_valid(in_valid), .in_ready(in_ready),
    .in_data(in_data), .out_valid(out_valid), .out_ready(out_ready),
    .out_data(out_data), .out_id(out_id)
  );

  // ---------------------------------------------------------------------------
  // Bookkeeping
  // ---------------------------------------------------------------------------
  int          seed;
  int unsigned rng;
  int          errors, test_errors, tests_run, tests_failed;
  longint      checks, handshakes;
  string       cur_test;

  // reference model
  int m_origin;
  bit m_stalled;
  int m_stall_id;

  // sources / scoreboard
  int unsigned      src_seq   [N];  // sequence number of the item on offer
  bit               src_pend  [N];  // source currently requests
  logic [WIDTH-1:0] cur_data  [N];  // payload of the item on offer
  int unsigned      exp_seq   [N];  // next sequence expected at the output
  int               in_hs     [N];
  int               out_hs    [N];
  int               wait_cnt  [N];
  int               pay_mode;

  // values sampled just before the clock edge
  bit               s_e_valid;
  int               s_e_id;
  logic             s_out_valid;
  logic [IDW-1:0]   s_out_id;
  logic [WIDTH-1:0] s_out_data;
  logic [N-1:0]     s_in_ready;

  // model-free stall tracker
  bit               p_stall;
  logic [IDW-1:0]   p_id;
  logic [WIDTH-1:0] p_data;

  // random stimulus knobs
  int cfg_arrive_pct, cfg_ready_pct, cfg_withdraw_pct, cfg_glitch_pct;
  int cfg_burst_pct, cfg_reset_permille;
  int k;
  event ev_check, ev_tick, ev_err;
  bit cfg_chaos;      // selected+stalled source may drop valid (payload stable)
  int stall_left;

  // ---------------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------------
  function automatic int unsigned rnd();
    rng ^= rng << 13;
    rng ^= rng >> 17;
    rng ^= rng << 5;
    return rng;
  endfunction

  function automatic bit rbit();
    return ((rnd() >> 7) & 32'd1) != 32'd0;
  endfunction

  function automatic bit chance(input int pct);
    return (int'(rnd() % 100) < pct);
  endfunction

  // Kept tiny on purpose: Verilator inlines tasks at every call site.  The
  // signal/oracle context of a failing check is printed once by p_report.
  task automatic err(input string msg);
    errors++;
    test_errors++;
    if (test_errors <= 10)
      $display("ERROR [%s] t=%0t N=%0d W=%0d: %s", cur_test, $time, N, WIDTH, msg);
    -> ev_err;
  endtask

  always @(ev_err) begin : p_report
    if (test_errors <= 10)
      $display("      context: in_valid=%b out_ready=%b rst_n=%b -> out_valid=%b out_id=%0d out_data=%h in_ready=%b | oracle origin=%0d stalled=%0d id=%0d",
               in_valid, out_ready, rst_n, out_valid, out_id, out_data, in_ready,
               m_origin, m_stalled, m_stall_id);
    if (errors > 200) begin
      $display("TB_RESULT FAIL N=%0d WIDTH=%0d seed=%0d errors=%0d (aborted)", N, WIDTH, seed, errors);
      $finish;
    end
  end

  function automatic logic [WIDTH-1:0] payload(input int id, input int unsigned seq);
    logic [31:0] v;
    int unsigned bitpos;
    case (pay_mode)
      1: begin  // walking one / walking zero
        bitpos = (seq / 2) % WIDTH;
        v = 32'd1 << bitpos;
        if (seq[0]) v = ~v;
      end
      2: begin  // hashed
        v = ((seq + 32'd1) * 32'h9E3779B1) ^ (32'(id) * 32'h85EBCA6B) ^ (seq >> 3);
      end
      default: begin  // {id, seq}: id in the top 3 bits, incrementing sequence below
        v = seq & ((32'd1 << (WIDTH - 3)) - 32'd1);
        v = v | (32'(id) << (WIDTH - 3));
      end
    endcase
    return v[WIDTH-1:0];
  endfunction

  task automatic refresh_payloads(input int mode);
    pay_mode = mode;
    for (int i = 0; i < N; i++) cur_data[i] = payload(i, src_seq[i]);
  endtask

  task automatic begin_test(input string name);
    cur_test    = name;
    test_errors = 0;
  endtask

  task automatic end_test();
    tests_run++;
    if (test_errors == 0) $display("TEST_PASS %s", cur_test);
    else begin
      tests_failed++;
      $display("TEST_FAIL %s errors=%0d", cur_test, test_errors);
    end
  endtask

  // Reference selection: stalled selection wins, otherwise first valid source
  // circularly from the search origin.
  task automatic model_select(output bit v, output int id);
    v  = 0;
    id = 0;
    if (m_stalled) begin
      v  = 1;
      id = m_stall_id;
    end else begin
      for (int d = N - 1; d >= 0; d--) begin
        int c;
        c = (m_origin + d) % N;
        if (in_valid[c] === 1'b1) begin
          v  = 1;
          id = c;
        end
      end
    end
  endtask

  // Combinational check of all outputs against the oracle + protocol
  // properties.  The body lives in one event-triggered process (instead of a
  // task) so that Verilator does not replicate it at every call site.
  bit           e_valid;
  int           e_id;
  logic [N-1:0] e_rdy;
  int           ones;

  task automatic check_comb();
    -> ev_check;
    #1;
  endtask

  always @(ev_check) begin : p_check
    model_select(e_valid, e_id);
    checks++;
    if (out_valid !== e_valid) err("out_valid mismatch (AC-21/24)");
    e_rdy = '0;
    if (e_valid) begin
      if (out_id !== e_id[IDW-1:0]) err($sformatf("out_id expected %0d (AC-21/22/24)", e_id));
      if (out_data !== cur_data[e_id]) err($sformatf("out_data expected %h (AC-23/24)", cur_data[e_id]));
      if (out_ready) e_rdy[e_id] = 1'b1;
    end
    if (in_ready !== e_rdy) err($sformatf("in_ready expected %b", e_rdy));

    // ---- model-free properties ------------------------------------------
    ones = 0;
    for (int i = 0; i < N; i++) if (in_ready[i] === 1'b1) ones++;
    if (ones > 1) err("more than one in_ready asserted");
    if (^in_ready === 1'bx) err("in_ready has X");
    if (out_valid === 1'bx) err("out_valid is X");
    if (ones != 0 && !(out_ready === 1'b1 && out_valid === 1'b1)) err("in_ready without out_valid && out_ready");
    if (out_valid === 1'b1) begin
      if (ones != 0 && in_ready[out_id] !== 1'b1) err("in_ready asserted for a non-selected source");
      if (out_ready && in_ready[out_id] !== 1'b1) err("selected source not ready while out_ready");
      if (out_data !== in_data[out_id]) err("out_data is not the selected source's data");
      if (!cfg_chaos && in_valid[out_id] !== 1'b1) err("selected source is not requesting");
    end
    if (!cfg_chaos && (out_valid !== (|in_valid))) err("out_valid != |in_valid");
    if (p_stall && rst_n) begin
      if (out_valid !== 1'b1) err("stalled out_valid dropped (AC-24)");
      else begin
        if (out_id !== p_id) err("stalled out_id changed (AC-24)");
        if (out_data !== p_data) err("stalled out_data changed (AC-24)");
      end
    end

    s_e_valid   = e_valid;
    s_e_id      = e_id;
    s_out_valid = out_valid;
    s_out_id    = out_id;
    s_out_data  = out_data;
    s_in_ready  = in_ready;
  end

  // Drive one set of inputs and check the combinational response.  No clock.
  task automatic apply(input logic [N-1:0] v, input logic rdy);
    if (clk !== 1'b0) err("testbench clock phase error");
    in_valid  = v;
    out_ready = rdy;
    for (int i = 0; i < N; i++) begin
      if (v[i] || cfg_chaos) in_data[i] = cur_data[i];
      else                   in_data[i] = WIDTH'(rnd());  // idle sources carry garbage
    end
    #1;
    check_comb();
  endtask

  // One rising clock edge; update scoreboard and oracle from pre-edge samples.
  task automatic tick();
    clk = 1'b1;
    #1;
    -> ev_tick;
    #1;
    clk = 1'b0;
    #1;
  endtask

  always @(ev_tick) begin : p_tick
    if (rst_n) begin
      // source side: consume on the DUT's own in_ready
      for (int i = 0; i < N; i++) begin
        if (s_in_ready[i] === 1'b1) begin
          in_hs[i]++;
          src_seq[i]++;
          src_pend[i] = 0;
        end
      end
      // sink side: DUT's own output handshake
      if (s_out_valid === 1'b1 && out_ready) begin
        k = int'(s_out_id);
        handshakes++;
        out_hs[k]++;
        if (s_out_data !== payload(k, exp_seq[k]))
          err($sformatf("sequence error id=%0d expected %h got %h (AC-23)", k, payload(k, exp_seq[k]), s_out_data));
        exp_seq[k]++;
        for (int i = 0; i < N; i++) begin
          if (i == k) wait_cnt[i] = 0;
          else if (in_valid[i]) begin
            wait_cnt[i]++;
            if (wait_cnt[i] > N - 1)
              err($sformatf("source %0d waited more than N successful outputs (AC-25)", i));
          end
        end
      end
      for (int i = 0; i < N; i++) begin
        if (!in_valid[i]) wait_cnt[i] = 0;
        if (in_hs[i] != out_hs[i]) begin
          err($sformatf("source %0d: %0d input handshakes vs %0d output handshakes (loss/duplication)", i, in_hs[i], out_hs[i]));
          in_hs[i] = out_hs[i];
        end
        cur_data[i] = payload(i, src_seq[i]);
      end
      p_stall = (s_out_valid === 1'b1) && !out_ready;
      p_id    = s_out_id;
      p_data  = s_out_data;
      // oracle
      if (s_e_valid) begin
        if (out_ready) begin
          m_origin  = (s_e_id + 1) % N;
          m_stalled = 0;
        end else begin
          m_stalled  = 1;
          m_stall_id = s_e_id;
        end
      end
    end else begin
      p_stall = 0;
    end
  end

  // Asynchronous reset assertion (no clock edge involved).
  task automatic assert_reset();
    rst_n     = 1'b0;
    m_origin  = 0;
    m_stalled = 0;
    p_stall   = 0;
    for (int i = 0; i < N; i++) wait_cnt[i] = 0;
    #1;
  endtask

  task automatic release_reset();
    rst_n = 1'b1;
    #1;
  endtask

  function automatic logic [N-1:0] pend_vec();
    logic [N-1:0] v;
    for (int i = 0; i < N; i++) v[i] = src_pend[i];
    return v;
  endfunction

  // Put the search origin at p (requires: not stalled, out of reset).
  task automatic set_origin(input int p);
    logic [N-1:0] v;
    v = '0;
    v[(p + N - 1) % N] = 1'b1;
    apply(v, 1'b1);
    tick();
    if (m_origin != p) err("testbench could not set origin");
  endtask

  task automatic drain();
    int guard;
    guard = 0;
    while (pend_vec() != '0 && guard < 8 * N) begin
      apply(pend_vec(), 1'b1);
      tick();
      guard++;
    end
    if (pend_vec() != '0) err("drain did not finish");
    apply('0, 1'b1);
    tick();
  endtask

  task automatic gen_requests();
    for (int i = 0; i < N; i++) begin
      if (src_pend[i]) begin
        if (cfg_withdraw_pct > 0 && chance(cfg_withdraw_pct) &&
            (cfg_chaos || !(m_stalled && m_stall_id == i)))
          src_pend[i] = 0;  // withdrawn; the same item is offered again later
      end else if (chance(cfg_arrive_pct)) begin
        src_pend[i] = 1;
      end
    end
  endtask

  task automatic random_reset();
    logic [N-1:0] v;
    int           n;
    assert_reset();
    apply(pend_vec(), rbit());          // combinational view while in reset
    n = int'(rnd() % 3);
    for (int j = 0; j < n; j++) begin      // clock edges inside reset: no handshake possible
      if (rbit()) apply('0, rbit());
      else           apply(pend_vec(), 1'b0);
      tick();
    end
    apply(pend_vec(), 1'b0);
    release_reset();
    check_comb();
  endtask

  task automatic run_random(input int cycles);
    logic [N-1:0] v;
    logic         rdy;
    stall_left = 0;
    for (int c = 0; c < cycles; c++) begin
      if (cfg_reset_permille > 0 && int'(rnd() % 1000) < cfg_reset_permille) random_reset();
      gen_requests();
      if (chance(cfg_glitch_pct)) begin
        // combinational glitch between edges: must not disturb any state
        v = N'(rnd());
        if (m_stalled && !cfg_chaos) v[m_stall_id] = 1'b1;
        apply(v, rbit());
      end
      if (stall_left > 0) begin
        rdy = 1'b0;
        stall_left--;
      end else begin
        if (chance(cfg_burst_pct)) stall_left = 1 + int'(rnd() % 30);
        rdy = chance(cfg_ready_pct);
      end
      apply(pend_vec(), rdy);
      tick();
    end
    cfg_reset_permille = 0;
    cfg_withdraw_pct   = 0;
    cfg_glitch_pct     = 0;
    cfg_burst_pct      = 0;
    // a withdrawn-but-stalled selection (chaos) must still be flushed
    for (int j = 0; j < 2 && m_stalled; j++) begin
      apply(pend_vec(), 1'b1);
      tick();
    end
    cfg_chaos = 0;
    drain();
  endtask

  task automatic knobs(input int arrive, input int ready, input int withdraw,
                       input int glitch, input int burst, input int reset_pm, input bit chaos);
    cfg_arrive_pct     = arrive;
    cfg_ready_pct      = ready;
    cfg_withdraw_pct   = withdraw;
    cfg_glitch_pct     = glitch;
    cfg_burst_pct      = burst;
    cfg_reset_permille = reset_pm;
    cfg_chaos          = chaos;
  endtask

  // ---------------------------------------------------------------------------
  // Tests
  // ---------------------------------------------------------------------------
  task automatic t_reset_idle();
    begin_test("reset_idle");
    apply('0, 1'b0);
    apply('0, 1'b1);
    tick();
    apply('0, 1'b1);
    tick();
    // first request after reset: search starts at zero
    apply({N{1'b1}}, 1'b0);
    if (out_id !== '0) err("search after reset does not start at zero");
    apply('0, 1'b1);
    tick();
    end_test();
  endtask

  // AC-21: every pointer x every request combination x out_ready, purely
  // combinational (no clock edge between combinations).
  task automatic t_select_exhaustive();
    begin_test("select_exhaustive_ac21");
    for (int p = 0; p < N; p++) begin
      set_origin(p);
      for (int m = 0; m < (1 << N); m++) begin
        apply(N'(m), 1'b0);
        apply(N'(m), 1'b1);
      end
      apply('0, 1'b0);
    end
    // single-request walk with clocked handshakes from every pointer
    for (int p = 0; p < N; p++) begin
      for (int k = 0; k < N; k++) begin
        set_origin(p);
        apply(N'(1) << k, 1'b1);
        tick();
        if (m_origin != (k + 1) % N) err("oracle origin");
        apply('0, 1'b1);
        tick();
      end
    end
    end_test();
  endtask

  // AC-24 (exhaustive form): for every origin and every stalled ID, no request
  // combination may change the held selection.
  task automatic t_stall_exhaustive();
    logic [N-1:0] v;
    begin_test("stall_exhaustive_ac24");
    for (int p = 0; p < N; p++) begin
      for (int k = 0; k < N; k++) begin
        set_origin(p);
        apply(N'(1) << k, 1'b0);
        tick();                       // selection k is now stalled
        for (int m = 0; m < (1 << N); m++) begin
          v = N'(m);
          v[k] = 1'b1;
          apply(v, 1'b0);
          apply(v, 1'b1);
        end
        apply(N'(1) << k, 1'b0);
        tick();
        apply({N{1'b1}}, 1'b0);
        tick();
        apply(N'(1) << k, 1'b1);      // finally handshake
        tick();
        if (m_origin != (k + 1) % N) err("oracle origin after stall");
        apply('0, 1'b1);
        tick();
      end
    end
    end_test();
  endtask

  // AC-22: the pointer moves only on an output handshake.
  task automatic t_pointer_only_on_handshake();
    begin_test("pointer_only_on_handshake_ac22");
    set_origin(1 % N);
    // idle cycles, with and without out_ready
    for (int j = 0; j < 6; j++) begin
      apply('0, j[0]);
      tick();
    end
    apply({N{1'b1}}, 1'b0);
    if (out_id !== IDW'(1 % N)) err("pointer moved while idle");
    apply('0, 1'b0);
    tick();
    // out_ready toggling with no request does not move the pointer either
    for (int j = 0; j < 4; j++) begin
      apply('0, 1'b1);
      tick();
    end
    // stalled all-valid: N+3 edges without handshake, then one handshake
    for (int j = 0; j < N + 3; j++) begin
      apply({N{1'b1}}, 1'b0);
      tick();
    end
    apply({N{1'b1}}, 1'b1);
    tick();
    apply({N{1'b1}}, 1'b1);
    if (out_id !== IDW'(2 % N)) err("pointer did not advance by exactly one source after handshake");
    for (int i = 0; i < N; i++) src_pend[i] = 1;
    drain();
    end_test();
  endtask

  // AC-22/25: all sources valid, no stalls: one accept per cycle, cyclic order.
  task automatic t_all_valid_no_stall();
    int prev;
    begin_test("all_valid_no_stall_ac22_ac25");
    for (int i = 0; i < N; i++) src_pend[i] = 1;
    prev = -1;
    for (int c = 0; c < 6 * N; c++) begin
      for (int i = 0; i < N; i++) src_pend[i] = 1;
      apply({N{1'b1}}, 1'b1);
      if (out_valid !== 1'b1) err("no output although all sources request");
      if (prev >= 0 && int'(out_id) != (prev + 1) % N) err("order is not cyclic");
      prev = int'(out_id);
      tick();
    end
    for (int i = 0; i < N; i++) src_pend[i] = 0;
    apply('0, 1'b1);
    tick();
    end_test();
  endtask

  // AC-25: sustained contention with random backpressure.
  task automatic t_all_valid_backpressure(input int cycles);
    longint h0;
    begin_test("all_valid_backpressure_ac25");
    h0 = handshakes;
    stall_left = 0;
    for (int c = 0; c < cycles; c++) begin
      logic rdy;
      for (int i = 0; i < N; i++) src_pend[i] = 1;
      if (stall_left > 0) begin
        rdy = 1'b0;
        stall_left--;
      end else begin
        if (chance(5)) stall_left = 1 + int'(rnd() % 30);
        rdy = chance(60);
      end
      apply({N{1'b1}}, rdy);
      tick();
    end
    if (handshakes == h0) err("no handshakes in contention test");
    for (int i = 0; i < N; i++) src_pend[i] = 1;
    drain();
    end_test();
  endtask

  // AC-24: stall 1..30 cycles; requests in front of the held ID arrive and
  // leave during the stall; nothing may preempt.
  task automatic t_stall_directed();
    begin_test("stall_1_to_30_ac24");
    knobs(0, 0, 0, 0, 0, 0, 0);
    for (int len = 1; len <= 30; len++) begin
      for (int rep = 0; rep < 3; rep++) begin
        int k, o;
        o = m_origin;
        k = (o + 1 + int'(rnd() % (N - 1))) % N;   // not the origin itself
        src_pend[k] = 1;
        apply(pend_vec(), 1'b0);
        tick();                                    // stall cycle 1
        for (int c = 1; c < len; c++) begin
          for (int i = 0; i < N; i++) begin
            if (i != k) begin
              if (c == 1 && i == o) src_pend[i] = 1;      // highest-priority latecomer
              else if (rep == 1)    src_pend[i] = rbit();  // arrivals and departures
              else if (chance(40))  src_pend[i] = 1;
            end
          end
          apply(pend_vec(), 1'b0);
          tick();
        end
        if (len == 1) src_pend[o] = 1;             // latecomer in the handshake cycle
        apply(pend_vec(), 1'b1);
        if (out_id !== IDW'(k)) err("held selection was preempted");
        tick();
        drain();
      end
    end
    end_test();
  endtask

  // AC-23: walking-one / walking-zero payloads through every source.
  task automatic t_data_patterns();
    begin_test("data_patterns_ac23");
    refresh_payloads(1);
    knobs(70, 70, 0, 10, 2, 0, 0);
    run_random(2 * WIDTH * N * 4 + 64);
    refresh_payloads(0);
    end_test();
  endtask

  task automatic t_out_ready_never();
    begin_test("out_ready_never");
    set_origin(N - 1);
    src_pend[N / 2] = 1;
    for (int c = 0; c < 100; c++) begin
      if (c > 3) for (int i = 0; i < N; i++) if (i != N / 2) src_pend[i] = rbit();
      apply(pend_vec(), 1'b0);
      if (in_ready !== '0) err("in_ready without out_ready");
      if (out_id !== IDW'(N / 2)) err("selection changed during endless stall");
      tick();
    end
    for (int i = 0; i < N; i++) src_pend[i] = 1;
    drain();
    end_test();
  endtask

  // Asynchronous reset behaviour.
  task automatic t_reset_async();
    logic [N-1:0] v;
    begin_test("reset_async");
    // A: stalled selection on N-1 with origin 1 -> reset cancels it at once
    set_origin(1);
    v = '0; v[N-1] = 1'b1;
    apply(v, 1'b0);
    tick();
    v[0] = 1'b1; v[2] = 1'b1;
    apply(v, 1'b0);
    if (out_id !== IDW'(N - 1)) err("setup: selection not held");
    assert_reset();                       // no clock edge
    check_comb();
    if (out_valid !== 1'b1 || out_id !== '0) err("reset did not cancel the stalled selection immediately");
    apply('0, 1'b0);
    if (out_valid !== 1'b0) err("stalled valid survives reset");
    apply('0, 1'b1);
    if (out_valid !== 1'b0 || in_ready !== '0) err("activity in reset without requests");
    // B: release does not handshake or advance; first edge afterwards does
    apply(v, 1'b0);
    release_reset();
    check_comb();
    apply(v, 1'b1);
    apply(v, 1'b1);
    if (out_id !== '0) err("pointer moved at reset release");
    tick();                               // handshake source 0
    apply(v, 1'b1);
    if (out_id !== IDW'(2)) err("first handshake after reset did not advance to served+1");
    tick();                               // source 2
    apply(v, 1'b1);
    tick();                               // source N-1
    apply('0, 1'b1);
    tick();
    // C: pointer clear is immediate (pointer != 0, no stall)
    set_origin(N - 1);
    apply({N{1'b1}}, 1'b0);
    if (out_id !== IDW'(N - 1)) err("setup: origin");
    assert_reset();
    check_comb();
    if (out_id !== '0) err("reset did not clear the search origin immediately");
    // D: clock edges during reset latch nothing (no stall is recorded)
    v = '0; v[N-1] = 1'b1;
    apply(v, 1'b0);
    tick();
    tick();
    apply(v, 1'b0);
    release_reset();
    check_comb();
    v[1] = 1'b1;
    apply(v, 1'b0);
    if (out_id !== IDW'(1)) err("a stall was latched while in reset");
    tick();                               // now source 1 is stalled
    v[0] = 1'b1;
    apply(v, 1'b0);
    // E: narrow reset pulse between two edges
    assert_reset();
    release_reset();
    check_comb();
    if (out_id !== '0) err("narrow reset pulse did not clear state");
    apply(v, 1'b1);
    tick();
    apply(v, 1'b1);
    tick();
    apply(v, 1'b1);
    tick();
    apply('0, 1'b1);
    tick();
    // F: reset while idle with pointer != 0, released, pointer is zero
    set_origin(2);
    assert_reset();
    apply('0, 1'b1);
    tick();
    release_reset();
    apply({N{1'b1}}, 1'b0);
    if (out_id !== '0) err("pointer not zero after reset");
    apply('0, 1'b0);
    tick();
    end_test();
  endtask

  // ---------------------------------------------------------------------------
  // Main
  // ---------------------------------------------------------------------------
  initial begin
    seed = 1;
    void'($value$plusargs("SEED=%d", seed));
    rng = 32'(seed) ^ 32'h3c6ef372 ^ (32'(N) << 20) ^ (32'(WIDTH) << 8);
    if (rng == 0) rng = 32'h1234567;
    repeat (8) void'(rnd());
    errors = 0; tests_run = 0; tests_failed = 0; checks = 0; handshakes = 0;
    cur_test = "init";
    m_origin = 0; m_stalled = 0; m_stall_id = 0;
    p_stall = 0; pay_mode = 0; stall_left = 0;
    knobs(0, 0, 0, 0, 0, 0, 0);
    for (int i = 0; i < N; i++) begin
      src_seq[i] = 0; src_pend[i] = 0; exp_seq[i] = 0;
      in_hs[i] = 0; out_hs[i] = 0; wait_cnt[i] = 0;
    end
    refresh_payloads(0);

    if ($bits(out_id) != $clog2(N) || $bits(in_data) != N * WIDTH) begin
      $display("ERROR port width");
      errors++;
    end

    clk = 1'b0; rst_n = 1'b0; in_valid = '0; out_ready = 1'b0; in_data = '0;
    #1;
    clk = 1'b1; #1; clk = 1'b0; #1;      // an edge inside reset
    rst_n = 1'b1;
    #1;

    t_reset_idle();
    t_select_exhaustive();
    t_stall_exhaustive();
    t_pointer_only_on_handshake();
    t_all_valid_no_stall();
    t_all_valid_backpressure(3000);
    t_stall_directed();
    t_data_patterns();
    t_out_ready_never();
    t_reset_async();

    // strict ready/valid sources (never withdraw), several load profiles
    begin_test("random_strict_sources");
    knobs(50, 50, 0, 0, 3, 0, 0);  run_random(4000);
    knobs(90, 80, 0, 0, 1, 0, 0);  run_random(3000);
    knobs(10, 90, 0, 0, 0, 0, 0);  run_random(3000);
    knobs(95, 15, 0, 0, 5, 0, 0);  run_random(3000);
    knobs(30, 100, 0, 0, 0, 0, 0); run_random(2000);
    end_test();

    // independent sources with random arrivals and departures (AC-22/23)
    begin_test("random_arrivals_departures");
    refresh_payloads(2);
    knobs(50, 50, 30, 20, 3, 0, 0); run_random(5000);
    knobs(80, 30, 10, 30, 5, 0, 0); run_random(4000);
    knobs(20, 70, 50, 30, 2, 0, 0); run_random(4000);
    refresh_payloads(0);
    end_test();

    // random stalls 1..30 while requests change (AC-24)
    begin_test("random_stall_bursts");
    knobs(40, 60, 40, 50, 25, 0, 0); run_random(8000);
    end_test();

    // random asynchronous resets in the middle of traffic
    begin_test("random_with_resets");
    knobs(60, 50, 20, 20, 4, 30, 0); run_random(8000);
    end_test();

    // beyond the legal-input contract: even the stalled selected source may
    // drop valid (payload kept stable); ID / valid must still be held.
    begin_test("random_selected_withdraws_robustness");
    knobs(50, 40, 30, 20, 5, 10, 1); run_random(6000);
    end_test();

    $display("TB_STATS N=%0d WIDTH=%0d seed=%0d checks=%0d handshakes=%0d tests=%0d",
             N, WIDTH, seed, checks, handshakes, tests_run);
    if (errors == 0 && tests_failed == 0)
      $display("TB_RESULT PASS N=%0d WIDTH=%0d seed=%0d errors=0", N, WIDTH, seed);
    else
      $display("TB_RESULT FAIL N=%0d WIDTH=%0d seed=%0d errors=%0d", N, WIDTH, seed, errors);
    $finish;
  end
endmodule
