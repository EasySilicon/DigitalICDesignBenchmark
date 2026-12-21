// Self-checking testbench for serdes_rx_comma_aligner (task T01).
// Independent bit-serial oracle + explicit expectation scoreboard.
// Select a test with +TEST=<name> and a seed with +SEED=<n>.
`timescale 1ns/1ps
module tb_aligner;
  localparam logic [9:0] CP = 10'b0011111010;
  localparam logic [9:0] CN = 10'b1100000101;
  localparam int MAXB = 1 << 21;
  localparam int MAXE = 1 << 17;

  logic clk = 0, rst_n = 0, rx_valid = 0;
  logic [9:0] rx_bits = 0;
  wire locked, symbol_valid;
  wire [9:0] symbol_out;

  serdes_rx_comma_aligner dut (
    .clk(clk), .rst_n(rst_n), .rx_valid(rx_valid), .rx_bits(rx_bits),
    .locked(locked), .symbol_valid(symbol_valid), .symbol_out(symbol_out));

  always #5 clk = ~clk;

  // ------------------------------------------------------------ utilities
  int errors = 0;
  int checks = 0;
  string test_name;
  int unsigned rng;

  function automatic int unsigned rnd();
    rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5;
    return rng;
  endfunction
  function automatic int rr(input int n);  // 0..n-1
    return int'(rnd() % n);
  endfunction

  task automatic err(input string msg);
    errors++;
    $display("ERROR t=%0t test=%s rp=%0d: %s", $time, test_name, rp, msg);
    if (errors > 20) begin
      $display("TB_RESULT FAIL %s errors=%0d", test_name, errors);
      $fatal(1, "too many errors");
    end
  endtask

  // ------------------------------------------------------------ bit stream
  bit sb [0:MAXB-1];
  int wp = 0, rp = 0;
  logic [9:0] exps [0:MAXE-1];
  int exp_wp = 0, exp_rp = 0;
  bit explicit_en = 0;
  int exp_lock_bit = -1;   // stream index of the last training comma bit
  int exp_loss_bit = -1;   // stream index of the last bit of the 2nd bad marker

  task automatic new_stream();
    wp = 0; rp = 0; exp_wp = 0; exp_rp = 0; exp_lock_bit = -1; exp_loss_bit = -1;
  endtask
  task automatic add_bit(input bit b);
    sb[wp] = b; wp++;
  endtask
  task automatic add_bits(input logic [9:0] s, input int n);
    for (int i = 0; i < n; i++) add_bit(s[i]);
  endtask
  task automatic add_sym(input logic [9:0] s, input bit expect_out);
    add_bits(s, 10);
    if (expect_out) begin exps[exp_wp] = s; exp_wp++; end
  endtask
  function automatic bit tail_is_comma();
    logic [9:0] w;
    if (wp < 10) return 0;
    for (int i = 0; i < 10; i++) w[i] = sb[wp - 10 + i];
    return (w == CP) || (w == CN);
  endfunction
  task automatic add_junk(input int n);
    for (int i = 0; i < n; i++) add_bit((rnd() & 1) != 0);
    if (n > 0 && tail_is_comma()) sb[wp-1] = !sb[wp-1];
  endtask
  task automatic add_train(input logic [2:0] pol);
    for (int i = 0; i < 3; i++) add_sym(pol[i] ? CN : CP, 1'b0);
    exp_lock_bit = wp - 1;
  endtask
  function automatic logic [9:0] rand_payload();
    logic [9:0] s;
    case (rr(8))
      0: s = CP ^ (10'd1 << rr(10));
      1: s = CN ^ (10'd1 << rr(10));
      2: s = (rr(2) != 0) ? 10'h000 : 10'h3ff;
      3: s = {CP[4:0], CP[9:5]};
      default: s = 10'(rnd());
    endcase
    if (s == CP || s == CN) s = s ^ 10'h201;
    return s;
  endfunction
  // marker_mode: 0 good P, 1 good N, 2 bad (non-comma), 3 good random
  task automatic add_frame(input int marker_mode, input bit exp_payload, input bit exp_marker);
    for (int i = 0; i < 15; i++) add_sym(rand_payload(), exp_payload);
    case (marker_mode)
      0: add_sym(CP, exp_marker);
      1: add_sym(CN, exp_marker);
      2: add_sym(rand_payload(), exp_marker);
      default: add_sym((rr(2) != 0) ? CN : CP, exp_marker);
    endcase
  endtask

  // ------------------------------------------------------------ oracle
  bit o_locked = 0, o_miss = 0, o_emit = 0;
  logic [9:0] o_win = 0, o_sym = 0;
  logic [20:0] o_cf = 0;
  int o_nb = 0, o_symbit = 0, o_symidx = 0;
  int stat_lock = 0, stat_loss = 0, stat_sym = 0, stat_rst = 0;
  int cov_phase [0:9];
  int bitpos = 0;  // position inside the slice currently processed

  task automatic oracle_reset();
    o_locked = 0; o_miss = 0; o_emit = 0; o_win = 0; o_cf = 0;
    o_nb = 0; o_symbit = 0; o_symidx = 0;
  endtask

  task automatic oracle_bit(input bit b);
    bit isc;
    o_win = {b, o_win[9:1]};
    if (o_nb < 10) o_nb++;
    isc = (o_nb >= 10) && (o_win == CP || o_win == CN);
    if (!o_locked) begin
      o_cf = {o_cf[19:0], isc};
      if (o_cf[0] && o_cf[10] && o_cf[20]) begin
        o_locked = 1; o_symbit = 0; o_symidx = 0; o_miss = 0; o_cf = 0;
        stat_lock++; cov_phase[bitpos]++;
      end
    end else begin
      o_symbit++;
      if (o_symbit == 10) begin
        o_symbit = 0;
        if (o_symidx == 15 && !isc && o_miss) begin
          o_locked = 0; o_cf = 0; stat_loss++;
        end else begin
          if (o_symidx == 15) o_miss = !isc;
          o_emit = 1; o_sym = o_win; stat_sym++;
        end
        o_symidx = (o_symidx + 1) % 16;
      end
    end
  endtask

  // ------------------------------------------------------------ checking
  bit prev_locked = 0;
  task automatic check_outputs(input bit valid);
    checks++;
    if (locked !== o_locked)
      err($sformatf("locked=%0b expected %0b", locked, o_locked));
    if (symbol_valid !== o_emit)
      err($sformatf("symbol_valid=%0b expected %0b", symbol_valid, o_emit));
    if (o_emit && symbol_valid && symbol_out !== o_sym)
      err($sformatf("symbol_out=%03h expected %03h", symbol_out, o_sym));
    if (!valid && symbol_valid) err("symbol_valid on invalid input cycle");
    if (symbol_valid === 1'b1 && locked !== 1'b1) err("symbol_valid while unlocked");
    if (explicit_en) begin
      if (symbol_valid === 1'b1) begin
        if (exp_rp >= exp_wp) err("unexpected extra symbol");
        else if (symbol_out !== exps[exp_rp])
          err($sformatf("explicit: symbol %0d = %03h expected %03h", exp_rp, symbol_out, exps[exp_rp]));
        exp_rp++;
      end
      if (locked === 1'b1 && !prev_locked) begin
        if (!(exp_lock_bit >= rp - 10 && exp_lock_bit < rp))
          err($sformatf("explicit: lock rose at wrong slice, exp bit %0d", exp_lock_bit));
      end
      if (locked === 1'b0 && prev_locked) begin
        if (!(exp_loss_bit >= rp - 10 && exp_loss_bit < rp))
          err($sformatf("explicit: lock fell at wrong slice, exp bit %0d", exp_loss_bit));
      end
      if (exp_lock_bit >= 0 && exp_lock_bit < rp && exp_lock_bit >= rp - 10 && valid && locked !== 1'b1)
        err("explicit: lock not asserted immediately after final training bit");
    end
    prev_locked = (locked === 1'b1);
  endtask

  task automatic step(input bit valid);
    logic [9:0] chunk;
    @(negedge clk);
    o_emit = 0;
    rx_valid = valid;
    if (valid) begin
      for (int i = 0; i < 10; i++) chunk[i] = sb[rp + i];
      rp += 10;
      rx_bits = chunk;
      for (int i = 0; i < 10; i++) begin bitpos = i; oracle_bit(chunk[i]); end
    end else begin
      rx_bits = 10'(rnd());   // garbage must be ignored
      if (rr(4) == 0) rx_bits = (rr(2) != 0) ? CP : CN;
    end
    @(posedge clk); #1;
    check_outputs(valid);
  endtask

  task automatic drive_n(input int n, input int gap_pct);
    int done;
    done = 0;
    while (done < n && rp + 10 <= wp) begin
      if (rr(100) < gap_pct) step(1'b0);
      else begin step(1'b1); done++; end
    end
  endtask
  task automatic drive_all(input int gap_pct);
    while (rp + 10 <= wp) begin
      if (rr(100) < gap_pct) step(1'b0);
      else step(1'b1);
    end
    step(1'b0);
  endtask

  task automatic check_rst_low(input string where);
    if (locked !== 1'b0 || symbol_valid !== 1'b0)
      err($sformatf("reset (%s): locked=%0b symbol_valid=%0b", where, locked, symbol_valid));
  endtask

  // Clean reset between sub-tests (asserted away from clock edges).
  task automatic reset_dut();
    @(negedge clk); #2;
    rst_n = 0; rx_valid = 0;
    oracle_reset(); prev_locked = 0;
    #1; check_rst_low("assert");
    repeat (2) @(posedge clk);
    @(negedge clk); #2; rst_n = 1;
  endtask

  // Asynchronous reset pulse at a random point inside the clock period,
  // held over clock edges while valid commas are presented.
  task automatic async_reset_pulse();
    int d, hold;
    d = rr(9);
    #(d);                       // now at posedge + 1 + d (may straddle negedge)
    rst_n = 0;
    oracle_reset(); prev_locked = 0; stat_rst++;
    #0.2; check_rst_low("immediate");
    hold = rr(4);
    repeat (hold) begin
      @(negedge clk); rx_valid = 1'b1; rx_bits = (rr(2) != 0) ? CP : CN;
      @(posedge clk); #1; check_rst_low("held over clock edge");
    end
    @(negedge clk); rx_valid = 1'b0;
    #(1 + rr(8));               // release away from the rising edge
    rst_n = 1;
    #0.2; check_rst_low("release");
    if (rr(2) != 0) begin       // idle cycle after release must not advance state
      @(posedge clk); #1; check_rst_low("idle after release");
    end
  endtask

  task automatic expect_true(input bit c, input string msg);
    if (!c) err(msg);
  endtask
  task automatic end_explicit();
    if (exp_rp != exp_wp)
      err($sformatf("explicit: emitted %0d symbols, expected %0d", exp_rp, exp_wp));
  endtask

  // ------------------------------------------------------------ tests
  // AC-05: all offsets, all polarity combinations, slice-crossing training.
  task automatic t_train();
    explicit_en = 1;
    for (int off = 0; off < 10; off++)
      for (int pol = 0; pol < 8; pol++) begin
        new_stream(); reset_dut();
        add_junk(off + 10 * rr(3));
        add_train(3'(pol));
        add_frame(3, 1, 1); add_frame(3, 1, 1);
        add_junk(9);   // <10 trailing bits: never a complete symbol
        drive_all(0);
        end_explicit();
        expect_true(locked === 1'b1, "not locked at end of train test");
      end
    for (int i = 0; i < 10; i++)
      expect_true(cov_phase[i] >= 8, $sformatf("phase %0d not covered", i));
  endtask

  // AC-06: long multi-frame payload, every symbol compared.
  task automatic t_payload();
    explicit_en = 1;
    for (int it = 0; it < 12; it++) begin
      new_stream(); reset_dut();
      add_junk(rr(40));
      add_train(3'(rnd()));
      for (int f = 0; f < 48; f++) add_frame(3, 1, 1);
      add_junk(9);
      drive_all(0);
      end_explicit();
      expect_true(locked === 1'b1, "not locked at end of payload test");
    end
  endtask

  // AC-07: mixed polarity, random gaps, all phases.
  task automatic t_gaps();
    explicit_en = 1;
    for (int off = 0; off < 10; off++)
      for (int it = 0; it < 6; it++) begin
        new_stream(); reset_dut();
        add_junk(off);
        add_train(3'(rnd()));
        for (int f = 0; f < 5; f++) add_frame(3, 1, 1);
        add_junk(9);
        drive_all(10 + 15 * it);
        end_explicit();
        expect_true(locked === 1'b1, "not locked at end of gap test");
      end
    for (int i = 0; i < 10; i++)
      expect_true(cov_phase[i] >= 6, $sformatf("phase %0d not covered", i));
  endtask

  // AC-08A: single miss tolerated, two consecutive misses drop lock, relock.
  task automatic t_loss();
    explicit_en = 1;
    for (int off = 0; off < 10; off++)
      for (int noff = 0; noff < 10; noff++) begin
        new_stream(); reset_dut();
        add_junk(off);
        add_train(3'(rnd()));
        add_frame(3, 1, 1);
        add_frame(2, 1, 1);          // single miss: still output, still locked
        add_frame(3, 1, 1);          // good marker clears the miss
        add_frame(2, 1, 1);          // miss 1 (output)
        add_frame(2, 1, 0);          // miss 2: lock drops, marker suppressed
        exp_loss_bit = wp - 1;
        // unlocked: payload-like data must not be output
        for (int k = 0; k < 3; k++) add_sym(rand_payload(), 0);
        add_junk(9);
        drive_all(((noff & 1) != 0) ? 30 : 0);
        expect_true(locked === 1'b0, "still locked after two bad markers");
        end_explicit();
        add_junk(noff);
        add_train(3'(rnd()));
        add_frame(3, 1, 1); add_frame(3, 1, 1);
        add_junk(9);
        drive_all(((noff & 2) != 0) ? 25 : 0);
        end_explicit();
        expect_true(locked === 1'b1, "did not relock");
      end
    expect_true(stat_loss == 100 && stat_lock == 200, "loss/relock count mismatch");
  endtask

  // AC-08A: bit slip (insert/delete 1..9 bits), oracle-checked.
  task automatic t_slip();
    explicit_en = 0;
    for (int s = 1; s < 10; s++)
      for (int v = 0; v < 8; v++) begin
        new_stream(); reset_dut();
        add_junk(rr(10));
        add_train(3'(rnd()));
        add_frame(3, 0, 0); add_frame(3, 0, 0);
        if ((v & 1) != 0) add_junk(s);                // inserted bits
        else begin                                    // s bits deleted from a frame
          add_bits(rand_payload(), 10 - s);
          for (int k = 0; k < 14; k++) add_sym(rand_payload(), 0);
          add_sym((rr(2) != 0) ? CN : CP, 0);
        end
        if ((v & 1) != 0) add_frame(3, 0, 0);
        add_frame(3, 0, 0);                           // 2nd expected marker missed here
        // gap that is not a multiple of 10 bits; else training abuts the slipped marker
        if ((v & 2) != 0) add_junk(1 + rr(9) + 10 * rr(2));
        add_train(3'(rnd()));
        add_frame(3, 0, 0); add_frame(3, 0, 0);
        add_junk(9);
        drive_all(((v & 4) != 0) ? 30 : 0);
        // Inserted bits + abutting training: the slipped marker that completes
        // after the loss point is the first new comma, so lock comes one comma
        // early (README, "Interpretation"); only the oracle check applies there.
        if ((v & 3) != 1)
          expect_true(locked === 1'b1, "not locked at end of slip test");
      end
    expect_true(stat_loss >= 60, "bit slips did not cause loss of lock");
    expect_true(stat_lock >= 144, "bit slips did not relock");
  endtask

  // AC-08B: asynchronous reset in every state.
  task automatic t_reset();
    explicit_en = 0;
    for (int it = 0; it < 150; it++) begin
      new_stream(); reset_dut();
      add_junk(rr(10));
      add_train(3'(rnd()));
      add_frame(3, 0, 0); add_frame(3, 0, 0);
      // land in junk / after 1-2 commas / right at lock / in payload / at a marker
      drive_n(rr(3) == 0 ? rr(5) : rr(40), ((it & 1) != 0) ? 30 : 0);
      async_reset_pulse();
      // remnant of the old stream must not be output and must not complete a lock
      drive_n(2 + rr(4), 0);
      expect_true(locked === 1'b0 || stat_lock > 0, "locked unexpectedly after reset");
      if (it % 3 == 0) begin
        drive_all(0);
        async_reset_pulse();
        new_stream();
      end else begin
        wp = rp;  // cut the old stream here
      end
      add_junk(rr(10));
      add_train(3'(rnd()));
      add_frame(3, 0, 0);
      add_junk(10);
      drive_all(((it & 2) != 0) ? 20 : 0);
      expect_true(locked === 1'b1, "did not relock after reset");
    end
    // Directed: reset after two accepted commas, a single further comma must not lock.
    for (int off = 0; off < 10; off++) begin
      new_stream(); reset_dut();
      add_junk(off);
      add_sym(CP, 0); add_sym(CN, 0);
      add_junk(10 - off);            // complete the slice holding the 2nd comma's end
      drive_all(0);
      async_reset_pulse();
      new_stream();
      add_junk(off);
      add_sym(CP, 0); add_sym(rand_payload(), 0); add_sym(rand_payload(), 0);
      add_junk(10);
      drive_all(0);
      expect_true(locked === 1'b0, "locked from pre-reset training remnants");
    end
    // Directed: stream after reset starts with the 9-bit tail of a comma.
    for (int pol = 0; pol < 2; pol++) begin
      new_stream(); reset_dut();
      add_train(3'(rnd())); add_frame(3, 0, 0); drive_all(0);
      async_reset_pulse();
      new_stream();
      for (int i = 1; i < 10; i++) add_bit((pol != 0) ? CN[i] : CP[i]);
      add_sym(CP, 0); add_sym(CN, 0);
      for (int k = 0; k < 4; k++) add_sym(rand_payload(), 0);
      drive_all(0);
      expect_true(locked === 1'b0, "locked using reset-state bits as a comma");
    end
    expect_true(stat_rst >= 150, "reset count");
  endtask

  // Near-miss training patterns.
  task automatic t_false();
    explicit_en = 0;
    for (int off = 0; off < 10; off++)
      for (int v = 0; v < 6; v++) begin
        logic [9:0] c;
        int locks0;
        c = (rr(2) != 0) ? CN : CP;
        new_stream(); reset_dut();
        locks0 = stat_lock;
        add_junk(off);
        case (v)
          0: begin  // two commas, non-comma, two commas: no lock
            add_sym(CP, 0); add_sym(CN, 0); add_sym(rand_payload(), 0);
            add_sym(CN, 0); add_sym(CP, 0); add_sym(rand_payload(), 0);
          end
          1: begin  // two commas, one extra bit, two commas: no lock
            add_sym(c, 0); add_sym(c, 0); add_bit(rr(2) != 0);
            add_sym(c, 0); add_sym(c, 0); add_sym(10'h155, 0);
          end
          2: begin  // same-polarity commas overlapping by one bit (9 apart)
            add_sym(c, 0); add_bits(c >> 1, 9); add_bits(c >> 1, 9);
            add_sym(10'h2aa, 0);
          end
          3: begin  // comma, overlapped comma 9 later, then two more 10 apart: lock
            add_sym(c, 0); add_sym(c, 0); add_bits(c >> 1, 9); add_sym(c, 0); add_sym(c, 0);
            add_frame(3, 0, 0);
          end
          4: begin  // one bit missing between commas
            add_sym(c, 0); add_bits(c, 9); add_sym(c, 0); add_bits(~c, 9); add_sym(~c, 0);
            add_sym(10'h0f0, 0);
          end
          default: begin  // four-plus commas: lock after the third only
            add_train(3'(rnd())); add_sym(CP, 0); add_sym(CN, 0); add_frame(3, 0, 0);
          end
        endcase
        add_junk(10);
        drive_all(v * 12);
        if (v == 0 || v == 1 || v == 2 || v == 4)
          expect_true(locked === 1'b0 && stat_lock == locks0, "false lock on near-miss training");
        else
          expect_true(stat_lock == locks0 + 1, "expected exactly one lock");
      end
  endtask

  // Random soup: everything mixed, with gaps and asynchronous resets.
  task automatic t_random();
    int gap;
    explicit_en = 0;
    new_stream(); reset_dut();
    for (int seg = 0; seg < 1500; seg++) begin
      case (rr(12))
        0, 1: add_junk(rr(26));
        2, 3, 4: begin
          int n; n = 3 + rr(3);
          add_junk(rr(10));
          for (int i = 0; i < n; i++) add_sym((rr(2) != 0) ? CN : CP, 0);
        end
        5, 6, 7, 8: begin
          int n; n = 1 + rr(5);
          for (int i = 0; i < n; i++) add_frame((rr(4) == 0) ? 2 : 3, 0, 0);
        end
        9: begin add_sym(CP, 0); if (rr(2) != 0) add_sym(CN, 0); end
        10: add_bits(10'(rnd()), 1 + rr(9));
        default: for (int i = 0; i < 4; i++) add_sym(rand_payload(), 0);
      endcase
      gap = (rr(3) == 0) ? rr(80) : 0;
      while (rp + 10 <= wp) begin
        if (rr(100) < gap) step(1'b0); else step(1'b1);
        if (rr(400) == 0) async_reset_pulse();
      end
      if (wp > MAXB - 4096) begin
        // restart the buffer; a reset keeps oracle and DUT consistent
        new_stream(); reset_dut();
      end
    end
    expect_true(stat_lock > 50 && stat_loss > 20 && stat_sym > 2000, "random coverage too low");
    for (int i = 0; i < 10; i++)
      expect_true(cov_phase[i] > 0, $sformatf("random: phase %0d never locked", i));
  endtask

  initial begin
    int seed;
    seed = 1;
    test_name = "train";
    void'($value$plusargs("SEED=%d", seed));
    void'($value$plusargs("TEST=%s", test_name));
    rng = 32'(seed) * 32'd2654435761 + 32'h9e3779b9;
    if (rng == 0) rng = 32'h1234567;
    repeat (8) void'(rnd());
    for (int i = 0; i < 10; i++) cov_phase[i] = 0;
    #1; check_rst_low("power-on");
    if (test_name == "train") t_train();
    else if (test_name == "payload") t_payload();
    else if (test_name == "gaps") t_gaps();
    else if (test_name == "loss") t_loss();
    else if (test_name == "slip") t_slip();
    else if (test_name == "reset") t_reset();
    else if (test_name == "false") t_false();
    else if (test_name == "random") t_random();
    else err("unknown test name");
    $display("TB_STATS test=%s seed=%0d checks=%0d locks=%0d losses=%0d symbols=%0d resets=%0d",
             test_name, seed, checks, stat_lock, stat_loss, stat_sym, stat_rst);
    if (errors == 0 && checks > 0) $display("TB_RESULT PASS %s", test_name);
    else $display("TB_RESULT FAIL %s errors=%0d", test_name, errors);
    $finish;
  end
endmodule
