// -----------------------------------------------------------------------------
// tb_fifo : self-checking testbench for synchronous_fifo (task T02)
//
// Independent scoreboard: a SystemVerilog queue that is updated from the
// *testbench's* view of the protocol (it never copies DUT handshake outputs).
// Every cycle the DUT's in_ready / out_valid / out_data are compared with the
// model before the rising clock edge.
//
// Plusargs: +SEED=<int>  (default 1)   +NTXN=<int> accepted random writes
// Output  : "TEST_RESULT name=<test> status=PASS|FAIL" per test and a final
//           "TB_RESULT PASS|FAIL ..." line.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module tb_fifo #(
  parameter int WIDTH = 8,
  parameter int DEPTH = 3
);
  logic             clk, rst_n;
  logic             in_valid, in_ready;
  logic [WIDTH-1:0] in_data;
  logic             out_valid, out_ready;
  logic [WIDTH-1:0] out_data;

  synchronous_fifo #(.WIDTH(WIDTH), .DEPTH(DEPTH)) dut (
    .clk(clk), .rst_n(rst_n),
    .in_valid(in_valid), .in_ready(in_ready), .in_data(in_data),
    .out_valid(out_valid), .out_ready(out_ready), .out_data(out_data)
  );

  // ------------------------------------------------------------------ model
  logic [WIDTH-1:0] q [$];          // reference queue (testbench only)
  int               errors;
  int               n_wr, n_rd;     // accepted writes / reads (model view)
  int               n_checks;
  bit               hold_v;         // previous cycle was a stalled output
  logic [WIDTH-1:0] hold_d;
  int               max_occ;
  int unsigned      rng;
  int               seed, ntxn;
  int               test_err0;
  int               n_tests, n_tests_failed;

  function automatic int unsigned rnd();
    rng ^= rng << 13;
    rng ^= rng >> 17;
    rng ^= rng << 5;
    return rng;
  endfunction

  function automatic logic [WIDTH-1:0] rnd_data();
    int unsigned r;
    r = rnd();
    return WIDTH'(r ^ (r >> 11));
  endfunction

  task automatic fail(input string msg);
    errors++;
    if (errors <= 25)
      $display("ERROR t=%0t W=%0d D=%0d occ=%0d: %s", $time, WIDTH, DEPTH, q.size(), msg);
  endtask

  task automatic test_begin(input string name);
    test_err0 = errors;
  endtask

  task automatic test_end(input string name);
    n_tests++;
    if (errors == test_err0) $display("TEST_RESULT name=%s status=PASS", name);
    else begin
      n_tests_failed++;
      $display("TEST_RESULT name=%s status=FAIL", name);
    end
  endtask

  // Compare the DUT's combinational outputs with the model. Called with the
  // clock low and inputs settled.
  task automatic check_outputs(input bit want_rd);
    bit exp_valid, exp_ready;
    exp_valid = (q.size() > 0);
    exp_ready = (q.size() < DEPTH) || (want_rd && exp_valid);
    n_checks++;
    if (out_valid !== exp_valid)
      fail($sformatf("out_valid=%b expected %b", out_valid, exp_valid));
    if (in_ready !== exp_ready)
      fail($sformatf("in_ready=%b expected %b (out_ready=%b)", in_ready, exp_ready, want_rd));
    if (exp_valid && out_data !== q[0])
      fail($sformatf("out_data=%h expected head %h", out_data, q[0]));
    if (hold_v && (out_valid !== 1'b1 || out_data !== hold_d))
      fail($sformatf("stalled output changed: valid=%b data=%h held %h", out_valid, out_data, hold_d));
    if (q.size() > DEPTH) fail("model occupancy above DEPTH (testbench bug)");
  endtask

  // One full clock cycle. Entered and left with clk low.
  task automatic cycle(input bit want_wr, input logic [WIDTH-1:0] value, input bit want_rd);
    bit exp_valid, exp_ready, push, pop;
    if (clk !== 1'b0) fail("testbench clock phase error");
    in_valid  = want_wr;
    in_data   = value;
    out_ready = want_rd;
    #4;
    check_outputs(want_rd);
    exp_valid = (q.size() > 0);
    exp_ready = (q.size() < DEPTH) || (want_rd && exp_valid);
    push = want_wr && exp_ready;
    pop  = want_rd && exp_valid;
    hold_v = exp_valid && !want_rd;
    hold_d = exp_valid ? q[0] : '0;
    #1 clk = 1'b1;
    // oracle: check/pop the old head before appending the new tail
    if (pop)  begin void'(q.pop_front()); n_rd++; end
    if (push) begin q.push_back(value);   n_wr++; end
    if (q.size() > max_occ) max_occ = q.size();
    #5 clk = 1'b0;
  endtask

  task automatic idle(input int n);
    for (int i = 0; i < n; i++) cycle(1'b0, 'x, 1'b0);
  endtask

  // Blocking helpers used by directed tests (honour ready/valid hold).
  task automatic write1(input logic [WIDTH-1:0] value);
    int guard;
    int target;
    target = n_wr + 1;
    guard = 0;
    while (n_wr < target && guard < 4 * DEPTH + 8) begin
      cycle(1'b1, value, 1'b0);
      guard++;
    end
    if (n_wr < target) fail("write1 timed out");
  endtask

  task automatic read1();
    if (q.size() == 0) fail("read1 called on empty model (testbench bug)");
    cycle(1'b0, 'x, 1'b1);
  endtask

  task automatic drain();
    int guard;
    guard = 0;
    while (q.size() > 0 && guard < DEPTH + 4) begin
      cycle(1'b0, 'x, 1'b1);
      guard++;
    end
    if (q.size() != 0) fail("drain timed out");
  endtask

  task automatic fill();
    while (q.size() < DEPTH) cycle(1'b1, rnd_data(), 1'b0);
  endtask

  // Asynchronous reset.
  //  assert_high : assert rst_n while clk is high (else while clk is low)
  //  release_high: release rst_n while clk is high (else while clk is low)
  //  rst_cycles  : rising clock edges seen while reset is asserted, with
  //                in_valid/out_ready wiggling (nothing may be stored)
  task automatic async_reset(input bit assert_high, input bit release_high, input int rst_cycles);
    in_valid  = 1'b0;
    out_ready = 1'b0;
    if (assert_high) begin
      // a regular idle rising edge, then assert in the high phase
      #4; check_outputs(1'b0);
      #1 clk = 1'b1;
      #2 rst_n = 1'b0;
      q.delete(); hold_v = 1'b0;
      #1;
      if (out_valid !== 1'b0) fail("AC-13 out_valid not cleared asynchronously (clk high)");
      if (in_ready  !== 1'b1) fail("AC-13 FIFO not empty/ready during reset (clk high)");
      #2 clk = 1'b0;
    end else begin
      #2 rst_n = 1'b0;
      q.delete(); hold_v = 1'b0;
      #1;
      if (out_valid !== 1'b0) fail("AC-13 out_valid not cleared asynchronously (clk low)");
      if (in_ready  !== 1'b1) fail("AC-13 FIFO not empty/ready during reset (clk low)");
    end
    // clock edges while in reset: must stay empty whatever the inputs do
    for (int i = 0; i < rst_cycles; i++) begin
      void'(rnd()); in_valid = rng[0];
      in_data   = rnd_data();
      out_ready = rng[5];
      #4;
      if (out_valid !== 1'b0) fail("AC-13 out_valid high while reset asserted");
      #1 clk = 1'b1;
      #2;
      if (out_valid !== 1'b0) fail("AC-13 out_valid high after edge in reset");
      #3 clk = 1'b0;
    end
    in_valid  = 1'b0;
    out_ready = 1'b0;
    if (release_high) begin
      #5 clk = 1'b1;
      #2 rst_n = 1'b1;
      #1;
      if (out_valid !== 1'b0) fail("AC-13 out_valid high right after release (clk high)");
      #2 clk = 1'b0;
    end else begin
      #2 rst_n = 1'b1;
      #1;
      if (out_valid !== 1'b0) fail("AC-13 out_valid high right after release (clk low)");
    end
    // model is empty; the very next rising edge is a normal operating edge
  endtask

  // ------------------------------------------------------------ directed tests
  task automatic t_reset_state();
    test_begin("reset_state");
    // power-up reset already applied by main; FIFO must be empty and ready
    #1;
    if (out_valid !== 1'b0) fail("out_valid not 0 after reset");
    if (in_ready  !== 1'b1) fail("in_ready not 1 after reset");
    idle(3);
    cycle(1'b0, 'x, 1'b1);     // read on empty does nothing
    cycle(1'b0, 'x, 1'b1);
    test_end("reset_state");
  endtask

  task automatic t_no_fallthrough();
    logic [WIDTH-1:0] d;
    test_begin("no_fallthrough");
    for (int i = 0; i < 2 * DEPTH + 3; i++) begin
      d = rnd_data();
      // empty + write + out_ready: out_valid must be 0 this cycle
      cycle(1'b1, d, 1'b1);
      if (q.size() != 1) fail("item not stored on write into empty FIFO");
      // next cycle the item is visible and is popped
      cycle(1'b0, 'x, 1'b1);
      if (q.size() != 0) fail("item not returned the cycle after the write");
      cycle(1'b0, 'x, 1'b1);
    end
    test_end("no_fallthrough");
  endtask

  task automatic t_fill_drain();
    test_begin("fill_exact_capacity");
    for (int rep = 0; rep < 4; rep++) begin
      // write-only until full
      for (int i = 0; i < DEPTH; i++) begin
        cycle(1'b1, rnd_data(), 1'b0);
        if (q.size() != i + 1) fail("write-only: write not accepted below capacity");
      end
      // extra write attempts must be refused (same held data), nothing lost
      begin
        logic [WIDTH-1:0] extra;
        extra = rnd_data();
        for (int i = 0; i < 5; i++) cycle(1'b1, extra, 1'b0);
        if (q.size() != DEPTH) fail("overflow write changed occupancy");
        // held write goes in right after one pop frees a slot
        cycle(1'b0, 'x, 1'b1);
        cycle(1'b1, extra, 1'b0);
        if (q.size() != DEPTH) fail("write after single pop not accepted");
        cycle(1'b1, rnd_data(), 1'b0);
        if (q.size() != DEPTH) fail("second overflow write accepted");
      end
      // read-only until empty, then reads on empty
      for (int i = 0; i < DEPTH; i++) cycle(1'b0, 'x, 1'b1);
      if (q.size() != 0) fail("read-only drain did not empty the FIFO");
      cycle(1'b0, 'x, 1'b1);
      cycle(1'b0, 'x, 1'b1);
      // shift the pointer phase for the next repetition
      for (int i = 0; i <= rep; i++) begin write1(rnd_data()); read1(); end
    end
    test_end("fill_exact_capacity");
  endtask

  task automatic t_full_replace();
    test_begin("full_simultaneous_rw");
    fill();
    for (int i = 0; i < 6 * DEPTH + 5; i++) begin
      cycle(1'b1, rnd_data(), 1'b1);
      if (q.size() != DEPTH) fail("occupancy changed on simultaneous read/write at full");
      if ((i % 4) == 3) begin
        // still full: a lone write is refused, output stalled
        cycle(1'b1, rnd_data(), 1'b0);
        if (q.size() != DEPTH) fail("write accepted at full without pop");
      end
    end
    drain();
    test_end("full_simultaneous_rw");
  endtask

  task automatic t_alternating();
    test_begin("alternating_and_simultaneous");
    // strict write / read alternation
    for (int i = 0; i < 4 * DEPTH + 2; i++) begin
      cycle(1'b1, rnd_data(), 1'b0);
      cycle(1'b0, 'x, 1'b1);
    end
    // simultaneous read/write at every occupancy 1..DEPTH
    for (int occ = 1; occ <= DEPTH; occ++) begin
      drain();
      for (int i = 0; i < occ; i++) write1(rnd_data());
      for (int i = 0; i < 3 * DEPTH + 1; i++) begin
        cycle(1'b1, rnd_data(), 1'b1);
        if (q.size() != occ) fail("simultaneous read/write changed occupancy");
      end
    end
    // two writes, one read pattern and the reverse
    drain();
    for (int i = 0; i < 6 * DEPTH; i++) begin
      cycle(1'b1, rnd_data(), 1'b0);
      cycle(1'b1, rnd_data(), 1'b1);
      cycle(1'b0, 'x, 1'b1);
      cycle(1'b0, 'x, 1'b1);
    end
    drain();
    test_end("alternating_and_simultaneous");
  endtask

  task automatic t_stall();
    logic [WIDTH-1:0] pend;
    bit               have_pend;
    test_begin("output_stall_1_to_30");
    for (int n = 1; n <= 30; n++) begin
      // start from occupancy (n % DEPTH) + 1 so every pointer phase is hit
      drain();
      for (int i = 0; i < (n % DEPTH) + 1; i++) write1(rnd_data());
      have_pend = 1'b0;
      // n stalled cycles; the input keeps pushing (obeying valid hold) so the
      // FIFO fills up and then refuses writes while the head must not move.
      for (int i = 0; i < n; i++) begin
        bit w;
        w = have_pend || ((rnd() % 4) != 0);
        if (w && !have_pend) pend = rnd_data();
        have_pend = w && !(q.size() < DEPTH);
        cycle(w, pend, 1'b0);
      end
      // release the stall: withdraw nothing, pop the head
      cycle(have_pend, pend, 1'b1);
      have_pend = 1'b0;
    end
    drain();
    test_end("output_stall_1_to_30");
  endtask

  task automatic t_wrap();
    test_begin("pointer_wrap");
    // bursts of k writes then k reads, for every k and many rotations
    for (int rep = 0; rep < 8; rep++) begin
      for (int k = 1; k <= DEPTH; k++) begin
        for (int i = 0; i < k; i++) write1(rnd_data());
        if (q.size() != k) fail("wrap: burst write lost an item");
        for (int i = 0; i < k; i++) read1();
        if (q.size() != 0) fail("wrap: burst read left an item");
      end
    end
    // keep the FIFO at DEPTH-1 / DEPTH while the pointers go round many times
    fill();
    for (int i = 0; i < 20 * DEPTH + 7; i++) begin
      read1();
      cycle(1'b1, rnd_data(), 1'b0);
      if (q.size() != DEPTH) fail("wrap: refill after pop failed");
      cycle(1'b1, rnd_data(), 1'b0);
      if (q.size() != DEPTH) fail("wrap: overflow accepted");
    end
    drain();
    test_end("pointer_wrap");
  endtask

  task automatic t_async_reset();
    int occ;
    test_begin("async_reset");
    for (int v = 0; v < 48; v++) begin
      // occupancy: 1 (nonempty), DEPTH (full), then random 0..DEPTH
      case (v % 4)
        0:       occ = 1;
        1:       occ = DEPTH;
        2:       occ = int'(rnd() % (DEPTH + 1));
        default: occ = (DEPTH > 1) ? DEPTH - 1 : 1;
      endcase
      // rotate pointers so the reset hits non-zero pointer values
      for (int i = 0; i < (v % (DEPTH + 1)); i++) begin write1(rnd_data()); read1(); end
      for (int i = 0; i < occ; i++) write1(rnd_data());
      if (v % 3 == 0 && q.size() > 0) cycle(1'b0, 'x, 1'b0);   // stalled head
      async_reset(v[2], v[3], v % 4);
      // first edge after release is a normal edge: write is accepted,
      // and no stale item may ever appear
      if (v[0]) begin
        cycle(1'b1, rnd_data(), 1'b1);
        if (q.size() != 1) fail("AC-13 first write after reset release not accepted");
      end else begin
        cycle(1'b0, 'x, 1'b1);
        cycle(1'b0, 'x, 1'b1);
      end
      // full capacity must be available again and ordering intact
      fill();
      cycle(1'b1, rnd_data(), 1'b0);
      if (q.size() != DEPTH) fail("AC-13 capacity wrong after reset");
      drain();
      cycle(1'b0, 'x, 1'b1);
    end
    test_end("async_reset");
  endtask

  // ------------------------------------------------------------- random tests
  // pw/pr: percent probability of offering a write / being ready to read.
  // mode 0 fixed probabilities, mode 1 bursty (re-drawn every 1..64 cycles),
  // p_rst: per-mille probability of an asynchronous reset per cycle.
  task automatic random_phase(input string name, input int target_wr,
                              input int pw0, input int pr0, input bit bursty,
                              input int p_rst);
    int               pw, pr, burst_left, wr0, guard;
    bit               pend;
    logic [WIDTH-1:0] pend_d;
    bit               w, r;
    test_begin(name);
    pw = pw0; pr = pr0; burst_left = 0; pend = 1'b0;
    wr0 = n_wr; guard = 0;
    while (n_wr - wr0 < target_wr && guard < 400 * target_wr + 100000) begin
      guard++;
      if (bursty) begin
        if (burst_left == 0) begin
          burst_left = 1 + int'(rnd() % 64);
          case (rnd() % 5)
            0: pw = 0;  1: pw = 10;  2: pw = 50;  3: pw = 90;  default: pw = 100;
          endcase
          case (rnd() % 5)
            0: pr = 0;  1: pr = 10;  2: pr = 50;  3: pr = 90;  default: pr = 100;
          endcase
          if (pw == 0 && pr == 0) pw = 50;
        end
        burst_left--;
      end
      if (p_rst != 0 && int'(rnd() % 1000) < p_rst) begin
        begin void'(rnd()); async_reset(rng[3], rng[7], int'(rng[15:8] % 3)); end
        pend = 1'b0;
      end
      // ready/valid hold: a refused write stays asserted with the same data
      if (pend) w = 1'b1;
      else begin
        w = (int'(rnd() % 100) < pw);
        if (w) pend_d = rnd_data();
      end
      r = (int'(rnd() % 100) < pr);
      pend = w && !((q.size() < DEPTH) || (r && q.size() > 0));
      cycle(w, pend_d, r);
    end
    if (n_wr - wr0 < target_wr) fail("random phase did not reach its transaction target");
    // finish any held write, then drain
    while (pend) begin
      pend = !(q.size() < DEPTH);
      cycle(1'b1, pend_d, 1'b1);
    end
    drain();
    test_end(name);
  endtask

  // --------------------------------------------------------------------- main
  int wr_before_random;
  initial begin
    seed = 1;
    ntxn = 100000;
    void'($value$plusargs("SEED=%d", seed));
    void'($value$plusargs("NTXN=%d", ntxn));
    rng = 32'(seed) * 32'h9E3779B1 + 32'(WIDTH * 131 + DEPTH) + 32'h1234567;
    if (rng == 0) rng = 32'hDEADBEEF;
    errors = 0; n_wr = 0; n_rd = 0; n_checks = 0; hold_v = 0; max_occ = 0;
    n_tests = 0; n_tests_failed = 0;

    // power-up: asynchronous reset with no clock edge at all
    clk = 1'b0; rst_n = 1'b1; in_valid = 1'b0; in_data = 'x; out_ready = 1'b0;
    #1 rst_n = 1'b0;
    #3;
    if (out_valid !== 1'b0) fail("out_valid not 0 during power-up reset (no clock)");
    #2 rst_n = 1'b1;

    t_reset_state();
    t_no_fallthrough();
    t_fill_drain();
    t_full_replace();
    t_alternating();
    t_stall();
    t_wrap();
    t_async_reset();

    wr_before_random = n_wr;
    random_phase("random_balanced",     ntxn / 5 + 1, 50, 50, 1'b0, 0);
    random_phase("random_write_heavy",  ntxn / 5 + 1, 90, 35, 1'b0, 0);
    random_phase("random_read_heavy",   ntxn / 5 + 1, 35, 90, 1'b0, 0);
    random_phase("random_bursty",       ntxn / 5 + 1, 50, 50, 1'b1, 0);
    random_phase("random_with_resets",  ntxn / 5 + 1, 60, 55, 1'b1, 4);

    test_begin("random_volume");
    if (n_wr - wr_before_random < ntxn)
      fail($sformatf("only %0d accepted random writes, need %0d", n_wr - wr_before_random, ntxn));
    if (max_occ != DEPTH) fail("FIFO never reached full occupancy");
    if (q.size() != 0) fail("FIFO not empty at end of test");
    test_end("random_volume");

    if (errors == 0)
      $display("TB_RESULT PASS WIDTH=%0d DEPTH=%0d seed=%0d accepted_writes=%0d accepted_reads=%0d random_writes=%0d checks=%0d tests=%0d",
               WIDTH, DEPTH, seed, n_wr, n_rd, n_wr - wr_before_random, n_checks, n_tests);
    else
      $display("TB_RESULT FAIL WIDTH=%0d DEPTH=%0d seed=%0d errors=%0d failed_tests=%0d",
               WIDTH, DEPTH, seed, errors, n_tests_failed);
    $finish;
  end

  // watchdog
  initial begin
    #2000000000;
    $display("TB_RESULT FAIL watchdog timeout");
    $finish;
  end
endmodule
