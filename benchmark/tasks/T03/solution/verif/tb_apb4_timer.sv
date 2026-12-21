// -----------------------------------------------------------------------------
// Self-checking testbench for apb4_timer (benchmark T03).
//
// Independent cycle-accurate scoreboard: every clock cycle the testbench
//   1. drives the APB pins while clk is low,
//   2. checks all combinational outputs against the model (pre-edge view),
//   3. computes the model's next state from the pre-edge state,
//   4. applies the rising edge, commits the model, and re-checks the outputs
//      against the post-edge state with the pins still held.
// The DUT is treated as a black box (no hierarchical references).
//
// Plusargs:  +TEST=<name>  +SEED=<int>
// Exit:      "TB_RESULT PASS ..." and $finish, or "TB_RESULT FAIL ..." + $fatal
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module tb_apb4_timer;

  // When 1 the testbench additionally checks this implementation's documented
  // design choice that PRDATA is zero whenever there is no valid read access.
  parameter bit STRICT_PRDATA_IDLE = 1'b1;

  localparam logic [11:0] A_CTRL = 12'h000, A_LOAD = 12'h004,
                          A_COUNT = 12'h008, A_STAT = 12'h00c;

  logic        clk, rst_n;
  logic        PSEL, PENABLE, PWRITE;
  logic [11:0] PADDR;
  logic [31:0] PWDATA;
  logic [3:0]  PSTRB;
  logic [2:0]  PPROT;
  wire  [31:0] PRDATA;
  wire         PREADY, PSLVERR, irq;

  apb4_timer dut (
    .clk(clk), .rst_n(rst_n), .PSEL(PSEL), .PENABLE(PENABLE), .PWRITE(PWRITE),
    .PADDR(PADDR), .PWDATA(PWDATA), .PSTRB(PSTRB), .PPROT(PPROT),
    .PRDATA(PRDATA), .PREADY(PREADY), .PSLVERR(PSLVERR), .irq(irq)
  );

  // ------------------------------------------------------------ scoreboard --
  logic [2:0]  m_ctrl;
  logic [31:0] m_load, m_count;
  logic        m_pend;

  int unsigned errors;
  int unsigned checks;
  int unsigned cycles;
  int unsigned n_term, n_reload, n_clr, n_slverr, n_wr, n_rd, n_reset;
  int unsigned n_term_vs_cnt, n_term_vs_clr, n_term_vs_ctrl;

  string       test_name;
  int          seed;
  int unsigned rng;

  function automatic int unsigned rnd();
    rng ^= rng << 13;
    rng ^= rng >> 17;
    rng ^= rng << 5;
    return rng;
  endfunction

  function automatic int unsigned rnd_n(input int unsigned n);
    return (rnd() >> 4) % n;
  endfunction

  task automatic fail(input string msg);
    errors++;
    if (errors <= 20)
      $display("ERROR [%s seed=%0d] t=%0t cycle=%0d: %s", test_name, seed, $time, cycles, msg);
  endtask

  function automatic bit addr_valid(input logic [11:0] a);
    return (a == A_CTRL) || (a == A_LOAD) || (a == A_COUNT) || (a == A_STAT);
  endfunction

  function automatic logic [31:0] model_read(input logic [11:0] a);
    case (a)
      A_CTRL:  return {29'd0, m_ctrl};
      A_LOAD:  return m_load;
      A_COUNT: return m_count;
      A_STAT:  return {31'd0, m_pend};
      default: return 32'd0;
    endcase
  endfunction

  function automatic logic [31:0] merge(input logic [31:0] oldv, input logic [31:0] newv,
                                        input logic [3:0] strb);
    logic [31:0] r;
    r = oldv;
    for (int i = 0; i < 4; i++) if (strb[i]) r[8*i +: 8] = newv[8*i +: 8];
    return r;
  endfunction

  // Check every output against the model for the currently driven pins.
  task automatic check_outputs(input string where);
    logic acc, val;
    logic [31:0] exp_rd;
    acc = PSEL && PENABLE;
    val = addr_valid(PADDR);
    checks++;
    if (PREADY !== acc)
      fail($sformatf("%s PREADY=%b expected %b", where, PREADY, acc));
    if (PSLVERR !== (acc && !val))
      fail($sformatf("%s PSLVERR=%b expected %b addr=%h", where, PSLVERR, acc && !val, PADDR));
    if (irq !== (m_pend && m_ctrl[2]))
      fail($sformatf("%s irq=%b expected %b (pending=%b ctrl=%b)", where, irq,
                     m_pend && m_ctrl[2], m_pend, m_ctrl));
    if (acc && !PWRITE) begin
      exp_rd = val ? model_read(PADDR) : 32'd0;
      if (PRDATA !== exp_rd)
        fail($sformatf("%s PRDATA=%h expected %h addr=%h", where, PRDATA, exp_rd, PADDR));
    end else if (STRICT_PRDATA_IDLE) begin
      if (PRDATA !== 32'd0)
        fail($sformatf("%s PRDATA=%h expected 0 outside read access", where, PRDATA));
    end else if ($isunknown(PRDATA)) begin
      fail($sformatf("%s PRDATA has X/Z bits: %h", where, PRDATA));
    end
  endtask

  // One full clock cycle with the given pin values.  Must be entered with
  // clk low; leaves clk low.  Period = 10 ns.
  //
  // The cycle body lives in ONE driver process; the cycle() task only hands a
  // request to it.  (Verilator inlines every task call, so keeping the body
  // out of the task keeps the compile time small.)
  event        ev_req, ev_done;
  logic        rq_sel, rq_en, rq_wr;
  logic [11:0] rq_addr;
  logic [31:0] rq_data;
  logic [3:0]  rq_strb;
  logic [2:0]  rq_prot;

  task automatic cycle(input logic sel, input logic en, input logic wr,
                       input logic [11:0] addr, input logic [31:0] data,
                       input logic [3:0] strb, input logic [2:0] prot);
    rq_sel = sel; rq_en = en; rq_wr = wr; rq_addr = addr;
    rq_data = data; rq_strb = strb; rq_prot = prot;
    -> ev_req;
    @(ev_done);
  endtask

  always @(ev_req) begin : cycle_driver
    logic        sel, en, wr;
    logic [11:0] addr;
    logic [31:0] data;
    logic [3:0]  strb;
    logic [2:0]  prot;
    logic [2:0]  n_ctrl;
    logic [31:0] n_load, n_count;
    logic        n_pend;
    logic        term;
    sel = rq_sel; en = rq_en; wr = rq_wr; addr = rq_addr;
    data = rq_data; strb = rq_strb; prot = rq_prot;
    if (clk !== 1'b0) fail("testbench clock phase error");
    PSEL = sel; PENABLE = en; PWRITE = wr; PADDR = addr;
    PWDATA = data; PSTRB = strb; PPROT = prot;
    #3;
    check_outputs("pre-edge");

    // ---- reference model: timer event from the pre-edge state ----
    n_ctrl = m_ctrl; n_load = m_load; n_count = m_count; n_pend = m_pend;
    term = 1'b0;
    if (rst_n === 1'b1) begin
      if (m_ctrl[0]) begin
        if (m_count != 32'd0) begin
          n_count = m_count - 32'd1;
        end else begin
          term   = 1'b1;
          n_pend = 1'b1;
          n_term++;
          if (m_ctrl[1]) begin n_count = m_load; n_reload++; end
          else           n_ctrl[0] = 1'b0;
        end
      end
      // ---- then APB write overrides of the same field ----
      if (sel && en && wr && addr_valid(addr)) begin
        n_wr++;
        case (addr)
          A_CTRL:  if (strb != 4'd0) begin
                     n_ctrl = 3'(merge({29'd0, m_ctrl}, data, strb));
                     if (term) n_term_vs_ctrl++;
                   end
          A_LOAD:  if (strb != 4'd0) n_load = merge(m_load, data, strb);
          A_COUNT: if (strb != 4'd0) begin
                     n_count = merge(m_count, data, strb);
                     if (term) n_term_vs_cnt++;
                   end
          A_STAT:  if (strb[0] && data[0]) begin
                     n_pend = 1'b0;
                     n_clr++;
                     if (term) n_term_vs_clr++;
                   end
          default: ;
        endcase
      end
      if (sel && en && !wr) n_rd++;
      if (sel && en && !addr_valid(addr)) n_slverr++;
    end else begin
      n_ctrl = 3'd0; n_load = 32'd0; n_count = 32'd0; n_pend = 1'b0;
    end

    #2;
    clk = 1'b1;
    #1;
    m_ctrl = n_ctrl; m_load = n_load; m_count = n_count; m_pend = n_pend;
    check_outputs("post-edge");
    // Full-state peek: read all four registers combinationally (no clock
    // edge, so no side effect) and compare them with the model.  This makes
    // every register observable on every cycle, including one-cycle windows
    // that ordinary bus traffic would not sample.
    for (int r = 0; r < 4; r++) begin
      PSEL = 1'b1; PENABLE = 1'b1; PWRITE = 1'b0; PADDR = 12'(4 * r);
      #0.5;
      checks++;
      if (PRDATA !== model_read(12'(4 * r)))
        fail($sformatf("state peek: register %h reads %h, model %h", 12'(4 * r), PRDATA,
                       model_read(12'(4 * r))));
    end
    PSEL = sel; PENABLE = en; PWRITE = wr; PADDR = addr;
    #2;
    clk = 1'b0;
    cycles++;
    -> ev_done;
  end

  // ------------------------------------------------------- bus primitives --
  task automatic idle(input int n = 1);
    repeat (n) cycle(0, 0, 0, 12'd0, 32'd0, 4'd0, 3'd0);
  endtask

  // Legal APB write: `setup` setup cycles (>=1) followed by one access cycle.
  task automatic apb_write(input logic [11:0] addr, input logic [31:0] data,
                           input logic [3:0] strb = 4'hf, input logic [2:0] prot = 3'd0,
                           input int setup = 1);
    repeat (setup) cycle(1, 0, 1, addr, data, strb, prot);
    cycle(1, 1, 1, addr, data, strb, prot);
  endtask

  task automatic apb_read(input logic [11:0] addr, input logic [2:0] prot = 3'd0,
                          input int setup = 1);
    repeat (setup) cycle(1, 0, 0, addr, 32'd0, 4'd0, prot);
    cycle(1, 1, 0, addr, 32'd0, 4'd0, prot);
  endtask

  // Read with an explicit expected value (directed tests double-check the
  // scoreboard itself against hand-computed numbers).
  task automatic apb_read_exp(input logic [11:0] addr, input logic [31:0] exp,
                              input string what);
    cycle(1, 0, 0, addr, 32'd0, 4'd0, 3'd0);
    PSEL = 1; PENABLE = 1; PWRITE = 0; PADDR = addr; PWDATA = 0; PSTRB = 0;
    #1;
    checks++;
    if (PRDATA !== exp)
      fail($sformatf("directed read %s addr=%h got %h expected %h", what, addr, PRDATA, exp));
    cycle(1, 1, 0, addr, 32'd0, 4'd0, 3'd0);
  endtask

  task automatic read_all();
    apb_read(A_CTRL); apb_read(A_LOAD); apb_read(A_COUNT); apb_read(A_STAT);
  endtask

  task automatic expect_irq(input logic exp, input string what);
    checks++;
    if (irq !== exp) fail($sformatf("directed irq %s got %b expected %b", what, irq, exp));
  endtask

  task automatic expect_model(input logic [2:0] ctrl, input logic [31:0] load,
                              input logic [31:0] count, input logic pend, input string what);
    checks++;
    if (m_ctrl !== ctrl || m_load !== load || m_count !== count || m_pend !== pend)
      fail($sformatf("directed model state %s: ctrl=%b load=%h count=%h pend=%b, expected ctrl=%b load=%h count=%h pend=%b",
                     what, m_ctrl, m_load, m_count, m_pend, ctrl, load, count, pend));
  endtask

  // ---------------------------------------------------------------- reset --
  task automatic model_reset();
    m_ctrl = 3'd0; m_load = 32'd0; m_count = 32'd0; m_pend = 1'b0;
  endtask

  // Power-on style reset: entered and left with clk low.
  task automatic reset_dut();
    clk = 1'b0; rst_n = 1'b0;
    PSEL = 0; PENABLE = 0; PWRITE = 0; PADDR = 0; PWDATA = 0; PSTRB = 0; PPROT = 0;
    model_reset();
    #2;
    check_outputs("in reset");
    #3; clk = 1'b1; #5; clk = 1'b0;
    #2;
    rst_n = 1'b1;
    #3;
    check_outputs("after reset release");
    probe_all_zero("after reset release");
    #3.75;
    n_reset++;
  endtask

  // Verify by reading (combinationally, no clock edge) that all registers are
  // zero.  Pins are restored afterwards.  Must be called with clk stable.
  task automatic probe_all_zero(input string where);
    logic s_sel, s_en, s_wr; logic [11:0] s_addr;
    s_sel = PSEL; s_en = PENABLE; s_wr = PWRITE; s_addr = PADDR;
    for (int r = 0; r < 4; r++) begin
      PSEL = 1; PENABLE = 1; PWRITE = 0; PADDR = 12'(4 * r);
      #0.25;
      checks++;
      if (PRDATA !== 32'd0)
        fail($sformatf("%s: register %h reads %h, expected 0 (no clock edge)", where, PADDR, PRDATA));
      if (irq !== 1'b0) fail($sformatf("%s: irq not 0", where));
      if (PREADY !== 1'b1 || PSLVERR !== 1'b0) fail($sformatf("%s: PREADY/PSLVERR wrong", where));
    end
    PSEL = s_sel; PENABLE = s_en; PWRITE = s_wr; PADDR = s_addr;
    #0.25;
  endtask

  // Asynchronous reset pulse asserted while clk is LOW.  Entered/left with
  // clk low.  `edges` rising edges occur while reset is held.  The pins keep
  // whatever the caller drove (e.g. an active write access), so this also
  // checks that nothing is committed under reset or by the release itself.
  task automatic async_reset_pulse(input int edges);
    #1.5;
    rst_n = 1'b0;                      // asserted while clk low, no edge yet
    model_reset();
    #0.5;
    check_outputs("async reset asserted (clk low)");
    probe_all_zero("async reset asserted (clk low)");
    n_reset++;
    #1.75;
    repeat (edges) begin
      clk = 1'b1;
      #1;
      check_outputs("edge under reset");
      probe_all_zero("edge under reset");
      #2.75;
      clk = 1'b0;
      #2;
      check_outputs("low under reset");
      cycles++;
      #3;
    end
    rst_n = 1'b1;                      // release with clk low, far from edge
    #1;
    check_outputs("after async release");
    probe_all_zero("after async release (no edge yet)");
    #2.75;
  endtask

  // Assert reset while clk is HIGH, right after a normal rising edge that may
  // have performed real work.  Checks that the clear is immediate.
  task automatic async_reset_while_high(input logic sel, input logic en, input logic wr,
                                        input logic [11:0] addr, input logic [31:0] data,
                                        input logic [3:0] strb);
    PSEL = sel; PENABLE = en; PWRITE = wr; PADDR = addr; PWDATA = data; PSTRB = strb;
    #3;
    check_outputs("pre-edge");
    #2;
    clk = 1'b1;                        // normal edge: DUT may update here
    #1.5;
    rst_n = 1'b0;                      // async assert during clk high
    model_reset();
    #0.5;
    check_outputs("async reset asserted (clk high)");
    probe_all_zero("async reset asserted (clk high)");
    #1.75;
    clk = 1'b0;
    cycles++;
    #2;
    probe_all_zero("reset held, clk low");
    rst_n = 1'b1;
    #1;
    check_outputs("after release");
    probe_all_zero("after release (no edge yet)");
    #4.5;
    n_reset++;
  endtask

  // ========================================================================
  // Directed tests
  // ========================================================================

  // AC-16: offsets, reserved bits, strobes, protection values, STATUS W1C.
  task automatic t_reg_access();
    logic [31:0] d;
    reset_dut();
    // reset values
    apb_read_exp(A_CTRL, 32'd0, "reset CTRL");
    apb_read_exp(A_LOAD, 32'd0, "reset LOAD");
    apb_read_exp(A_COUNT, 32'd0, "reset COUNT");
    apb_read_exp(A_STAT, 32'd0, "reset STATUS");
    // full writes / read back (timer disabled so COUNT holds)
    apb_write(A_LOAD, 32'hdead_beef);
    apb_read_exp(A_LOAD, 32'hdead_beef, "LOAD rw");
    apb_write(A_COUNT, 32'h1234_5678);
    apb_read_exp(A_COUNT, 32'h1234_5678, "COUNT rw");
    apb_read_exp(A_LOAD, 32'hdead_beef, "LOAD unaffected by COUNT write");
    // CTRL reserved bits ignored; use auto_reload|irq_enable only (enable=0)
    apb_write(A_CTRL, 32'hffff_fff6);
    apb_read_exp(A_CTRL, 32'h0000_0006, "CTRL reserved bits read zero");
    apb_write(A_CTRL, 32'h0000_0000);
    apb_read_exp(A_CTRL, 32'h0000_0000, "CTRL cleared");
    // walking ones / zeros on LOAD and COUNT
    for (int i = 0; i < 32; i++) begin
      apb_write(A_LOAD, 32'd1 << i);
      apb_read_exp(A_LOAD, 32'd1 << i, "LOAD walking one");
      apb_write(A_COUNT, ~(32'd1 << i));
      apb_read_exp(A_COUNT, ~(32'd1 << i), "COUNT walking zero");
    end
    // every strobe combination on every register
    for (int s = 0; s < 16; s++) begin
      d = rnd();
      apb_write(A_LOAD, d, 4'(s));
      apb_read(A_LOAD);
      d = rnd();
      apb_write(A_COUNT, d, 4'(s));
      apb_read(A_COUNT);
      d = rnd() & 32'hffff_fffe;       // keep enable low: registers stay put
      apb_write(A_CTRL, d, 4'(s));
      apb_read(A_CTRL);
      apb_write(A_STAT, rnd(), 4'(s));
      apb_read(A_STAT);
    end
    // explicit byte-lane expectations
    apb_write(A_LOAD, 32'h0000_0000);
    apb_write(A_LOAD, 32'haabb_ccdd, 4'b0101);
    apb_read_exp(A_LOAD, 32'h00bb_00dd, "LOAD strobe 0101");
    apb_write(A_LOAD, 32'h1122_3344, 4'b1010);
    apb_read_exp(A_LOAD, 32'h11bb_33dd, "LOAD strobe 1010");
    apb_write(A_LOAD, 32'hffff_ffff, 4'b0000);
    apb_read_exp(A_LOAD, 32'h11bb_33dd, "LOAD strobe 0000");
    apb_write(A_COUNT, 32'h0102_0304);
    apb_write(A_COUNT, 32'ha5a5_a5a5, 4'b1000);
    apb_read_exp(A_COUNT, 32'ha502_0304, "COUNT strobe 1000");
    apb_write(A_COUNT, 32'h5a5a_5a5a, 4'b0110);
    apb_read_exp(A_COUNT, 32'ha55a_5a04, "COUNT strobe 0110");
    // CTRL lives in byte 0 only
    apb_write(A_CTRL, 32'h0000_0000);
    apb_write(A_CTRL, 32'hffff_ffff, 4'b1110);
    apb_read_exp(A_CTRL, 32'h0, "CTRL strobe 1110 leaves byte0");
    apb_write(A_CTRL, 32'hffff_fff4, 4'b0001);
    apb_read_exp(A_CTRL, 32'h4, "CTRL strobe 0001");
    apb_write(A_CTRL, 32'h0000_0002, 4'b0001);
    apb_read_exp(A_CTRL, 32'h2, "CTRL rewrite");
    // all PPROT values behave identically on writes and reads
    for (int p = 0; p < 8; p++) begin
      d = rnd();
      apb_write(A_LOAD, d, 4'hf, 3'(p));
      apb_read(A_LOAD, 3'(p));
      apb_read_exp(A_LOAD, d, "PPROT write");
      apb_write(A_CTRL, 32'(p & 6), 4'hf, 3'(p));
      apb_read(A_CTRL, 3'(p));
    end
    // STATUS W1C: create pending with LOAD=0 one-shot
    apb_write(A_CTRL, 32'h0);
    apb_write(A_COUNT, 32'h0);
    apb_write(A_CTRL, 32'h1);          // enable, COUNT=0 -> terminal next edge
    idle(2);
    apb_read_exp(A_STAT, 32'h1, "pending set");
    apb_read_exp(A_CTRL, 32'h0, "one-shot cleared enable");
    apb_write(A_STAT, 32'h0000_0000, 4'hf);   // write zero: unchanged
    apb_read_exp(A_STAT, 32'h1, "STATUS write-zero keeps pending");
    apb_write(A_STAT, 32'hffff_fffe, 4'hf);   // bit0 = 0: unchanged
    apb_read_exp(A_STAT, 32'h1, "STATUS write ~1 keeps pending");
    apb_write(A_STAT, 32'hffff_ffff, 4'b1110); // strobe0 low: unchanged
    apb_read_exp(A_STAT, 32'h1, "STATUS W1C needs PSTRB[0]");
    apb_write(A_STAT, 32'hffff_ffff, 4'b0000);
    apb_read_exp(A_STAT, 32'h1, "STATUS zero strobe keeps pending");
    apb_write(A_STAT, 32'h0000_0001, 4'b0001);
    apb_read_exp(A_STAT, 32'h0, "STATUS W1C clears");
    apb_write(A_STAT, 32'hffff_ffff, 4'hf);   // cannot set by writing
    apb_read_exp(A_STAT, 32'h0, "STATUS cannot be set by write");
    read_all();
  endtask

  // AC-17: counting, terminal, reload against hand-computed expectations.
  task automatic t_count_modes();
    logic [31:0] ld;
    reset_dut();
    // ---- one-shot COUNT 3 -> 0 ----
    apb_write(A_COUNT, 32'd3);
    apb_write(A_CTRL, 32'h1);                 // enable committed at this edge
    expect_model(3'b001, 0, 3, 0, "armed");
    idle(1); expect_model(3'b001, 0, 2, 0, "3->2");
    idle(1); expect_model(3'b001, 0, 1, 0, "2->1");
    idle(1); expect_model(3'b001, 0, 0, 0, "1->0 (no pending yet)");
    idle(1); expect_model(3'b000, 0, 0, 1, "terminal: pending, enable cleared");
    idle(3); expect_model(3'b000, 0, 0, 1, "stays stopped");
    apb_read_exp(A_COUNT, 0, "COUNT after one-shot");
    apb_read_exp(A_CTRL, 0, "CTRL after one-shot");
    apb_read_exp(A_STAT, 1, "STATUS after one-shot");
    apb_write(A_STAT, 1);
    // ---- one-shot with LOAD nonzero: LOAD is not used without auto_reload
    apb_write(A_LOAD, 32'd9);
    apb_write(A_COUNT, 32'd1);
    apb_write(A_CTRL, 32'h1);
    idle(1); expect_model(3'b001, 9, 0, 0, "1->0");
    idle(1); expect_model(3'b000, 9, 0, 1, "terminal no reload");
    idle(2); expect_model(3'b000, 9, 0, 1, "hold");
    apb_write(A_STAT, 1);
    // ---- auto reload, LOAD = 0: pending every cycle, COUNT stays 0 ----
    apb_write(A_LOAD, 32'd0);
    apb_write(A_COUNT, 32'd0);
    apb_write(A_CTRL, 32'h3);
    idle(1); expect_model(3'b011, 0, 0, 1, "LOAD=0 reload");
    cycle(1, 0, 1, A_STAT, 1, 4'h1, 0);       // setup: terminal again
    cycle(1, 1, 1, A_STAT, 1, 4'h1, 0);       // clear beats set on this edge
    expect_model(3'b011, 0, 0, 0, "W1C beats terminal");
    idle(1); expect_model(3'b011, 0, 0, 1, "set again next edge");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);
    expect_model(3'b000, 0, 0, 0, "stopped/cleared");
    // ---- auto reload, LOAD = 1: period 2 ----
    apb_write(A_LOAD, 32'd1);
    apb_write(A_COUNT, 32'd1);
    apb_write(A_CTRL, 32'h3);
    idle(1); expect_model(3'b011, 1, 0, 0, "L1: 1->0");
    idle(1); expect_model(3'b011, 1, 1, 1, "L1: terminal reload");
    apb_write(A_STAT, 1);                     // 2 cycles: ->0, ->terminal(+clear)
    expect_model(3'b011, 1, 1, 0, "L1: clear coincides with terminal");
    idle(1); expect_model(3'b011, 1, 0, 0, "L1: 1->0 again");
    idle(1); expect_model(3'b011, 1, 1, 1, "L1: second terminal");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);
    // ---- auto reload, arbitrary LOAD: period LOAD+1 ----
    ld = 32'd5 + (rnd() % 7);
    apb_write(A_LOAD, ld);
    apb_write(A_COUNT, 32'd2);
    apb_write(A_CTRL, 32'h3);
    idle(2); expect_model(3'b011, ld, 0, 0, "arb: reached 0");
    idle(1); expect_model(3'b011, ld, ld, 1, "arb: reload");
    for (int unsigned i = 1; i <= ld; i++) begin
      idle(1); expect_model(3'b011, ld, ld - i, 1, "arb: counting down");
    end
    idle(1); expect_model(3'b011, ld, ld, 1, "arb: second reload");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);
    // ---- disabled timer does not count ----
    apb_write(A_COUNT, 32'd7);
    idle(5); expect_model(3'b000, ld, 7, 0, "disabled holds");
    apb_write(A_CTRL, 32'h2);                 // auto_reload without enable
    idle(3); expect_model(3'b010, ld, 7, 0, "auto_reload w/o enable holds");
    // disabled and COUNT=0 : no pending
    apb_write(A_COUNT, 32'd0);
    idle(3); expect_model(3'b010, ld, 0, 0, "disabled at zero: no event");
    apb_write(A_CTRL, 32'h0);
    // ---- borrow propagation across every bit boundary ----
    for (int i = 0; i < 32; i++) begin
      apb_write(A_COUNT, 32'd1 << i);
      apb_write(A_CTRL, 32'h1);
      idle(1);                                // exactly one decrement so far
      expect_model(3'b001, ld, (32'd1 << i) - 32'd1, 0, "borrow chain");
      cycle(1, 1, 1, A_CTRL, 32'h0, 4'h1, 0); // disable; this edge still counts
      if (i > 0) begin
        expect_model(3'b000, ld, (32'd1 << i) - 32'd2, 0, "borrow chain 2");
        apb_read_exp(A_COUNT, (32'd1 << i) - 32'd2, "borrow chain readback");
      end
      apb_write(A_STAT, 1);
    end
    apb_write(A_COUNT, 32'hffff_ffff);
    apb_write(A_CTRL, 32'h1);
    idle(3);
    apb_read_exp(A_COUNT, 32'hffff_fffb, "max count decrements");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_COUNT, 32'h8000_0000);
    apb_write(A_CTRL, 32'h1);
    idle(1);
    apb_read_exp(A_COUNT, 32'h7fff_fffe, "msb borrow");
    apb_write(A_CTRL, 32'h0);
    // ---- large reload value ----
    apb_write(A_LOAD, 32'hffff_ffff);
    apb_write(A_COUNT, 32'h0);
    apb_write(A_CTRL, 32'h3);
    idle(1); expect_model(3'b011, 32'hffff_ffff, 32'hffff_ffff, 1, "reload all-ones");
    idle(1); expect_model(3'b011, 32'hffff_ffff, 32'hffff_fffe, 1, "then decrement");
    apb_write(A_CTRL, 32'h0);
    read_all();
  endtask

  // AC-18: pending set/hold/clear and irq = pending & irq_enable.
  task automatic t_irq_w1c();
    reset_dut();
    expect_irq(0, "after reset");
    // pending without irq_enable
    apb_write(A_COUNT, 32'd1);
    apb_write(A_CTRL, 32'h1);
    idle(2);
    expect_model(3'b000, 0, 0, 1, "pending set");
    expect_irq(0, "pending but irq disabled");
    // irq follows irq_enable immediately after the committing edge
    cycle(1, 0, 1, A_CTRL, 32'h4, 4'h1, 0);
    expect_irq(0, "setup phase: not yet");
    cycle(1, 1, 1, A_CTRL, 32'h4, 4'h1, 0);
    expect_irq(1, "irq_enable committed");
    idle(4);
    expect_irq(1, "pending holds");
    apb_read_exp(A_STAT, 1, "pending holds (read does not clear)");
    expect_irq(1, "read does not clear");
    apb_write(A_CTRL, 32'h0);
    expect_irq(0, "irq_enable cleared");
    apb_read_exp(A_STAT, 1, "pending survives irq disable");
    apb_write(A_CTRL, 32'h4);
    expect_irq(1, "irq_enable set again");
    apb_write(A_STAT, 32'h0);
    expect_irq(1, "write zero does not clear");
    apb_write(A_STAT, 32'h1, 4'b1110);
    expect_irq(1, "W1C without strobe0 does not clear");
    apb_write(A_STAT, 32'h1, 4'b0001);
    expect_irq(0, "W1C clears irq");
    apb_read_exp(A_STAT, 0, "pending cleared");
    // irq asserted exactly on the terminal edge with irq_enable pre-set
    apb_write(A_COUNT, 32'd2);
    apb_write(A_CTRL, 32'h5);
    idle(1); expect_irq(0, "count 1");
    idle(1); expect_irq(0, "count 0, terminal not yet taken");
    idle(1); expect_irq(1, "terminal edge raises irq");
    apb_read_exp(A_CTRL, 32'h4, "enable cleared, irq_enable kept");
    apb_write(A_STAT, 32'h1);
    expect_irq(0, "cleared");
    // periodic interrupt with auto reload; clear each time
    apb_write(A_LOAD, 32'd3);
    apb_write(A_COUNT, 32'd3);
    apb_write(A_CTRL, 32'h7);
    for (int i = 0; i < 4; i++) begin
      while (!(m_pend)) idle(1);
      expect_irq(1, "periodic irq");
      apb_write(A_STAT, 32'h1);
      expect_irq(m_pend, "periodic clear");
    end
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 32'h1);
    expect_irq(0, "final");
    read_all();
  endtask

  // AC-19: setup has no side effects; commit in access; back-to-back.
  task automatic t_apb_protocol();
    reset_dut();
    apb_write(A_LOAD, 32'h1111_1111);
    apb_write(A_COUNT, 32'h2222_2222);
    // long setup phases with write data present: nothing may change
    repeat (6) cycle(1, 0, 1, A_LOAD, 32'hffff_ffff, 4'hf, 0);
    apb_read_exp(A_LOAD, 32'h1111_1111, "LOAD after aborted setup");
    repeat (6) cycle(1, 0, 1, A_COUNT, 32'hffff_ffff, 4'hf, 0);
    repeat (3) cycle(1, 0, 1, A_CTRL, 32'h7, 4'hf, 0);
    repeat (3) cycle(1, 0, 1, A_STAT, 32'h1, 4'hf, 0);
    apb_read_exp(A_COUNT, 32'h2222_2222, "COUNT after aborted setup");
    apb_read_exp(A_CTRL, 32'h0, "CTRL after aborted setup");
    // PENABLE without PSEL: not an access
    repeat (3) cycle(0, 1, 1, A_LOAD, 32'heeee_eeee, 4'hf, 0);
    repeat (3) cycle(0, 1, 1, A_CTRL, 32'h7, 4'hf, 0);
    repeat (2) cycle(0, 1, 0, A_LOAD, 32'h0, 4'h0, 0);
    apb_read_exp(A_LOAD, 32'h1111_1111, "LOAD after PENABLE w/o PSEL");
    apb_read_exp(A_CTRL, 32'h0, "CTRL after PENABLE w/o PSEL");
    // multi-cycle setup then access commits exactly once
    apb_write(A_LOAD, 32'h3333_3333, 4'hf, 0, 5);
    apb_read_exp(A_LOAD, 32'h3333_3333, "LOAD after long setup write");
    // back-to-back transfers without idle cycles
    apb_write(A_LOAD, 32'haaaa_0001);
    apb_write(A_COUNT, 32'hbbbb_0002);
    apb_write(A_LOAD, 32'hcccc_0003, 4'b0011);
    apb_write(A_COUNT, 32'hdddd_0004, 4'b1100);
    apb_write(A_CTRL, 32'h6);
    apb_read_exp(A_LOAD, 32'haaaa_0003, "b2b LOAD");
    apb_read_exp(A_COUNT, 32'hdddd_0002, "b2b COUNT");
    apb_read_exp(A_CTRL, 32'h6, "b2b CTRL");
    // write immediately followed by read of the same register and vice versa
    for (int i = 0; i < 8; i++) begin
      apb_write(A_LOAD, 32'h0100_0000 * i + i);
      apb_read_exp(A_LOAD, 32'h0100_0000 * i + i, "write->read");
      apb_write(A_COUNT, ~(32'h0100_0000 * i + i));
      apb_read_exp(A_COUNT, ~(32'h0100_0000 * i + i), "write->read COUNT");
    end
    // consecutive access cycles (PENABLE held): each access edge commits
    cycle(1, 0, 1, A_LOAD, 32'h0000_00a1, 4'hf, 0);
    cycle(1, 1, 1, A_LOAD, 32'h0000_00a1, 4'hf, 0);
    cycle(1, 1, 1, A_COUNT, 32'h0000_00a2, 4'hf, 0);
    cycle(1, 1, 1, A_LOAD, 32'h0000_b300, 4'b0010, 0);
    cycle(1, 1, 0, A_LOAD, 32'h0, 4'h0, 0);
    apb_read_exp(A_LOAD, 32'h0000_b3a1, "consecutive access LOAD");
    apb_read_exp(A_COUNT, 32'h0000_00a2, "consecutive access COUNT");
    // setup phase of a COUNT write must not disturb a running count
    apb_write(A_CTRL, 32'h0);
    apb_write(A_COUNT, 32'd20);
    apb_write(A_CTRL, 32'h1);
    repeat (4) cycle(1, 0, 1, A_COUNT, 32'd99, 4'hf, 0);
    expect_model(3'b001, 32'h0000_b3a1, 16, 0, "setup does not preload");
    cycle(1, 1, 1, A_COUNT, 32'd99, 4'hf, 0);
    expect_model(3'b001, 32'h0000_b3a1, 99, 0, "access preloads");
    idle(2);
    apb_read_exp(A_COUNT, 32'd96, "count continues after preload");
    apb_write(A_CTRL, 32'h0);
    read_all();
  endtask

  // AC-20 (part): unaligned / unknown addresses.
  task automatic t_invalid_addr();
    logic [11:0] a;
    reset_dut();
    apb_write(A_LOAD, 32'h0bad_f00d);
    apb_write(A_COUNT, 32'h0000_0040);
    apb_write(A_CTRL, 32'h6);
    // unaligned versions of valid registers
    for (int r = 0; r < 4; r++)
      for (int lo = 1; lo < 4; lo++) begin
        a = 12'(4 * r + lo);
        apb_write(a, 32'hffff_ffff, 4'hf);
        apb_read(a);
      end
    // every single upper address bit set, with every register index
    for (int b = 4; b < 12; b++)
      for (int r = 0; r < 4; r++) begin
        a = 12'((1 << b) | (4 * r));
        apb_write(a, 32'hffff_ffff, 4'hf);
        apb_read(a);
      end
    apb_write(12'h010, 32'h1); apb_read(12'h010);
    apb_write(12'hffc, 32'h1); apb_read(12'hffc);
    apb_write(12'hfff, 32'h1); apb_read(12'hfff);
    apb_write(12'h100, 32'h1); apb_read(12'h100);
    apb_read_exp(A_LOAD, 32'h0bad_f00d, "LOAD untouched by invalid writes");
    apb_read_exp(A_COUNT, 32'h0000_0040, "COUNT untouched by invalid writes");
    apb_read_exp(A_CTRL, 32'h6, "CTRL untouched by invalid writes");
    apb_read_exp(A_STAT, 32'h0, "STATUS untouched");
    // exhaustive address sweep (reads and writes) with the timer running
    apb_write(A_CTRL, 32'h3);
    for (int i = 0; i < 4096; i++) begin
      a = 12'(i);
      if (!addr_valid(a)) begin
        if (i[0]) apb_write(a, rnd(), 4'(rnd()), 3'(rnd()));
        else      apb_read(a, 3'(rnd()));
      end
    end
    // invalid STATUS-like write must not clear pending
    apb_write(A_CTRL, 32'h0);
    apb_write(A_COUNT, 32'h0);
    apb_write(A_CTRL, 32'h1);
    idle(1);
    apb_write(12'h00d, 32'h1, 4'hf);
    apb_write(12'h80c, 32'h1, 4'hf);
    apb_write(12'h01c, 32'h1, 4'hf);
    apb_read_exp(A_STAT, 32'h1, "pending not cleared by invalid address");
    // PSLVERR/PREADY stay low in setup at invalid addresses (checked in cycle)
    repeat (3) cycle(1, 0, 1, 12'h123, 32'h1, 4'hf, 0);
    repeat (3) cycle(0, 1, 0, 12'h123, 32'h1, 4'hf, 0);
    read_all();
  endtask

  // AC-20 (part): asynchronous reset.
  task automatic t_reset_async();
    reset_dut();
    // --- make everything nonzero, including irq ---
    apb_write(A_LOAD, 32'hcafe_f00d);
    apb_write(A_COUNT, 32'h0);
    apb_write(A_CTRL, 32'h7);
    idle(3);
    expect_irq(1, "irq before reset");
    PSEL = 0; PENABLE = 0;
    async_reset_pulse(0);                  // assert+release between edges
    expect_irq(0, "irq after reset");
    idle(2);
    expect_model(0, 0, 0, 0, "stays reset after release");
    read_all();
    // --- reset while a write access is on the bus, held across edges ---
    apb_write(A_LOAD, 32'h1357_9bdf);
    apb_write(A_COUNT, 32'h5);
    apb_write(A_CTRL, 32'h7);
    PSEL = 1; PENABLE = 1; PWRITE = 1; PADDR = A_LOAD; PWDATA = 32'hffff_ffff; PSTRB = 4'hf;
    async_reset_pulse(3);                  // 3 edges under reset: no commit
    // release happened with the access still active: nothing committed yet;
    // the next rising edge is a normal access edge and commits.
    cycle(1, 1, 1, A_LOAD, 32'hffff_ffff, 4'hf, 0);
    expect_model(0, 32'hffff_ffff, 0, 0, "first edge after release commits");
    apb_read_exp(A_LOAD, 32'hffff_ffff, "LOAD written after release");
    // --- deassertion itself does not count: reset state is disabled, and
    //     the CTRL write pending on the bus only takes effect at the edge ---
    PSEL = 1; PENABLE = 1; PWRITE = 1; PADDR = A_CTRL; PWDATA = 32'h7; PSTRB = 4'hf;
    async_reset_pulse(1);
    cycle(1, 1, 1, A_CTRL, 32'h7, 4'hf, 0);   // commits enable; no terminal yet
    expect_model(3'b111, 0, 0, 0, "enable committed, no event on this edge");
    idle(1);
    expect_model(3'b111, 0, 0, 1, "terminal one edge later");
    expect_irq(1, "irq");
    // --- assert while clk is high, right after an edge that set things ---
    async_reset_while_high(1, 1, 1, A_COUNT, 32'h1234_5678, 4'hf);
    expect_irq(0, "irq cleared by reset during clk high");
    idle(2);
    read_all();
    // --- reset during a counting run, then full functional re-check ---
    apb_write(A_LOAD, 32'd2);
    apb_write(A_COUNT, 32'd2);
    apb_write(A_CTRL, 32'h7);
    idle(4);
    async_reset_while_high(0, 0, 0, 12'd0, 32'd0, 4'd0);
    idle(3);
    expect_model(0, 0, 0, 0, "no counting after reset");
    apb_write(A_COUNT, 32'd1);
    apb_write(A_CTRL, 32'h5);
    idle(2);
    expect_irq(1, "works after reset");
    // very short reset glitch while clk low
    #1; rst_n = 1'b0; model_reset(); #0.1; rst_n = 1'b1; #0.9;
    check_outputs("after reset glitch");
    probe_all_zero("after reset glitch");
    #6.75;
    n_reset++;
    idle(2);
    read_all();
  endtask

  // AC-20 (part): same-edge priority between timer events and APB writes.
  task automatic t_same_edge();
    reset_dut();
    apb_write(A_LOAD, 32'h0000_0a0b);

    // (1) terminal (one-shot) vs full COUNT write: COUNT takes the written
    //     value, pending still set, enable still cleared.
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);   // enable=1, COUNT=0
    cycle(1, 1, 1, A_COUNT, 32'h0000_0055, 4'hf, 0);  // terminal edge + write
    expect_model(3'b000, 32'h0a0b, 32'h55, 1, "terminal vs COUNT write (one-shot)");
    apb_write(A_STAT, 1);

    // (2) terminal (auto reload) vs COUNT write: write beats reload.
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_COUNT, 32'h0000_0077, 4'hf, 0);
    expect_model(3'b011, 32'h0a0b, 32'h77, 1, "terminal vs COUNT write (reload)");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);

    // (3) terminal (auto reload) vs partial-strobe COUNT write: unstrobed
    //     bytes keep the OLD count (0), not the reload value.
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_COUNT, 32'hffff_ffff, 4'b0100, 0);
    expect_model(3'b011, 32'h0a0b, 32'h00ff_0000, 1, "terminal vs partial COUNT write");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);

    // (4) terminal (auto reload) vs zero-strobe COUNT write: reload happens.
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_COUNT, 32'hffff_ffff, 4'b0000, 0);
    expect_model(3'b011, 32'h0a0b, 32'h0a0b, 1, "zero-strobe COUNT write does not suppress reload");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);

    // (5) decrement vs COUNT write (full, partial, zero strobe).
    apb_write(A_COUNT, 32'h0001_0000);
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);          // COUNT = 0x10000, enabled
    cycle(1, 1, 1, A_COUNT, 32'hffff_ff00, 4'b0001, 0);
    expect_model(3'b001, 32'h0a0b, 32'h0001_0000, 0, "partial write keeps old bytes, no decrement");
    cycle(1, 1, 1, A_COUNT, 32'hffff_ffff, 4'b0000, 0);
    expect_model(3'b001, 32'h0a0b, 32'h0000_ffff, 0, "zero-strobe write does not block decrement");
    cycle(1, 1, 1, A_COUNT, 32'h0000_0003, 4'b1111, 0);
    expect_model(3'b001, 32'h0a0b, 32'h0000_0003, 0, "full write overrides decrement");
    cycle(1, 1, 0, A_COUNT, 32'h0, 4'b0000, 0);      // read access: decrement
    expect_model(3'b001, 32'h0a0b, 32'h0000_0002, 0, "read does not block decrement");
    apb_write(A_CTRL, 32'h0);                         // 2 more decrements -> 0
    expect_model(3'b000, 32'h0a0b, 32'h0, 0, "disable on the edge that reaches 0");
    idle(2);
    expect_model(3'b000, 32'h0a0b, 32'h0, 0, "disabled at 0: no terminal");

    // (6) terminal vs STATUS W1C: clear wins; zero strobe / zero data lose.
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);          // COUNT=0, reload mode
    cycle(1, 1, 1, A_STAT, 32'h1, 4'h1, 0);          // terminal + W1C
    expect_model(3'b011, 32'h0a0b, 32'h0a0b, 0, "W1C overrides set-pending");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_STAT, 32'h1, 4'b1110, 0);       // strobe0 low: set wins
    expect_model(3'b000, 32'h0a0b, 32'h0, 1, "W1C without strobe0 does not block set");
    apb_write(A_STAT, 1);
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_STAT, 32'hffff_fffe, 4'hf, 0);  // data0 = 0: set wins
    expect_model(3'b000, 32'h0a0b, 32'h0, 1, "STATUS write-zero does not block set");
    // pending already 1, terminal + clear on the same edge -> 0
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_STAT, 32'h1, 4'hf, 0);
    expect_model(3'b000, 32'h0a0b, 32'h0, 0, "W1C wins with pending already set");

    // (7) terminal (one-shot) vs CTRL write.
    //   strobe0 with enable=1 : enable stays 1 (write overrides auto-disable)
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h5, 4'h1, 0);
    expect_model(3'b101, 32'h0a0b, 32'h0, 1, "CTRL write overrides auto-disable");
    expect_irq(1, "irq right after same-edge terminal + irq_enable write");
    idle(1);
    expect_model(3'b100, 32'h0a0b, 32'h0, 1, "then one-shot disables");
    apb_write(A_STAT, 1);
    //   strobes nonzero but not byte 0: CTRL field keeps its OLD value
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h0, 4'b1000, 0);
    expect_model(3'b001, 32'h0a0b, 32'h0, 1, "non-byte0 CTRL write holds old enable");
    PSEL = 1; PENABLE = 1; PWRITE = 0; PADDR = A_CTRL; #1;
    checks++;
    if (PRDATA !== 32'h1) fail("directed: enable must be held by non-byte0 CTRL write on terminal edge");
    //   zero strobe: timer update goes through
    cycle(1, 1, 1, A_CTRL, 32'h7, 4'b0000, 0);
    expect_model(3'b000, 32'h0a0b, 32'h0, 1, "zero-strobe CTRL write: auto-disable happens");
    PSEL = 1; PENABLE = 1; PWRITE = 0; PADDR = A_CTRL; #1;
    checks++;
    if (PRDATA !== 32'h0) fail("directed: zero-strobe CTRL write must not block auto-disable");
    apb_write(A_STAT, 1);
    //   write that clears enable on the terminal edge: pending still set
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h0, 4'h1, 0);
    expect_model(3'b000, 32'h0a0b, 32'h0a0b, 1, "disable on terminal edge: event still happens");
    apb_write(A_STAT, 1);
    //   write that turns on auto_reload on the terminal edge: pre-edge
    //   auto_reload=0 so no reload; CTRL takes the written value
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    expect_model(3'b011, 32'h0a0b, 32'h0, 1, "auto_reload uses pre-edge value");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);

    // (8) terminal reload vs LOAD write: reload uses the pre-edge LOAD.
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_LOAD, 32'h1111_2222, 4'hf, 0);
    expect_model(3'b011, 32'h1111_2222, 32'h0a0b, 1, "reload uses pre-edge LOAD");
    apb_write(A_CTRL, 32'h0);
    apb_write(A_STAT, 1);

    // (9) enable written on the same edge COUNT is nonzero: no decrement on
    //     the committing edge (pre-edge enable = 0).
    apb_write(A_COUNT, 32'd10);
    cycle(1, 0, 1, A_CTRL, 32'h1, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h1, 4'h1, 0);
    expect_model(3'b001, 32'h1111_2222, 32'd10, 0, "no decrement on enabling edge");
    cycle(1, 0, 1, A_CTRL, 32'h0, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h0, 4'h1, 0);
    expect_model(3'b000, 32'h1111_2222, 32'd8, 0, "decrement on disabling edge");
    idle(2);
    expect_model(3'b000, 32'h1111_2222, 32'd8, 0, "stopped");

    // (10) invalid-address write on a terminal edge suppresses nothing.
    apb_write(A_COUNT, 32'h0);
    cycle(1, 0, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, A_CTRL, 32'h3, 4'h1, 0);
    cycle(1, 1, 1, 12'h00a, 32'hffff_ffff, 4'hf, 0);
    expect_model(3'b011, 32'h1111_2222, 32'h1111_2222, 1, "invalid write on terminal edge");
    apb_write(A_CTRL, 32'h0);
    read_all();
  endtask

  // ========================================================================
  // Randomized tests
  // ========================================================================
  function automatic logic [11:0] rnd_addr(input int unsigned bad_pct);
    logic [11:0] a;
    if (rnd_n(100) < bad_pct) begin
      case (rnd_n(4))
        0:       a = 12'(rnd());                                 // anything
        1:       a = 12'((rnd_n(4) << 2) | (1 + rnd_n(3)));      // unaligned
        2:       a = 12'((rnd_n(4) << 2) | (1 << (4 + rnd_n(8)))); // high bit
        default: a = 12'(16 + 4 * rnd_n(8));
      endcase
    end else begin
      a = 12'(rnd_n(4) << 2);
    end
    return a;
  endfunction

  function automatic logic [31:0] rnd_data(input logic [11:0] addr);
    logic [31:0] d;
    d = rnd();
    // keep COUNT / LOAD small most of the time so terminal events are common
    if (addr == A_COUNT || addr == A_LOAD) begin
      case (rnd_n(8))
        0, 1, 2: d = 32'(rnd_n(4));
        3, 4:    d = 32'(rnd_n(12));
        5:       d = d & 32'h0000_01ff;
        6:       d = 32'd1 << rnd_n(32);
        default: ;
      endcase
    end else if (addr == A_STAT) begin
      if (rnd_n(4) == 0) d[0] = 1'b1;
    end
    return d;
  endfunction

  function automatic logic [3:0] rnd_strb();
    case (rnd_n(8))
      0, 1, 2: return 4'hf;
      3:       return 4'h0;
      4:       return 4'h1;
      default: return 4'(rnd());
    endcase
  endfunction

  // Legal APB traffic: random transfers with random idle/setup lengths.
  task automatic t_random_apb(input int unsigned n_ops);
    logic [11:0] a; logic [31:0] d; logic [3:0] s;
    reset_dut();
    for (int unsigned i = 0; i < n_ops; i++) begin
      a = rnd_addr(8);
      d = rnd_data(a);
      s = rnd_strb();
      case (rnd_n(10))
        0, 1, 2, 3: apb_write(a, d, s, 3'(rnd()), 1 + (rnd_n(8) == 0 ? rnd_n(4) : 0));
        4, 5, 6:    apb_read(a, 3'(rnd()), 1 + (rnd_n(8) == 0 ? rnd_n(4) : 0));
        7:          apb_read(rnd_n(2) ? A_COUNT : A_STAT);
        default:    idle(1 + rnd_n(6));
      endcase
      if ((i % 512) == 511) read_all();
    end
    read_all();
  endtask

  // Arbitrary pin activity every cycle (includes back-to-back access cycles,
  // PENABLE without PSEL, changing pins between setup and access).
  task automatic t_random_pins(input int unsigned n_cycles);
    logic [11:0] a; logic [31:0] d; logic [3:0] s;
    logic sel, en, wr;
    reset_dut();
    for (int unsigned i = 0; i < n_cycles; i++) begin
      a   = rnd_addr(10);
      d   = rnd_data(a);
      s   = rnd_strb();
      sel = (rnd_n(4) != 0);
      en  = (rnd_n(3) != 0);
      wr  = (rnd_n(2) != 0);
      cycle(sel, en, wr, a, d, s, 3'(rnd()));
      if ((i % 1024) == 1023) read_all();
    end
    read_all();
  endtask

  // Race-focused: the timer free-runs with tiny periods while writes land on
  // random phases, so terminal edges collide with COUNT/STATUS/CTRL writes.
  task automatic t_random_collide(input int unsigned n_ops);
    logic [11:0] a; logic [31:0] d; logic [3:0] s;
    reset_dut();
    for (int unsigned i = 0; i < n_ops; i++) begin
      case (rnd_n(16))
        0:       begin a = A_LOAD;  d = 32'(rnd_n(4)); s = 4'hf; end
        1, 2:    begin a = A_COUNT; d = 32'(rnd_n(3)); s = rnd_n(3) ? 4'hf : 4'(rnd()); end
        3, 4, 5: begin a = A_CTRL;  d = rnd() | 32'h1; s = rnd_n(4) ? 4'h1 : 4'(rnd()); end
        6:       begin a = A_CTRL;  d = rnd();         s = 4'(rnd()); end
        7, 8, 9: begin a = A_STAT;  d = rnd() | 32'h1; s = rnd_n(4) ? 4'hf : 4'(rnd()); end
        10:      begin a = A_STAT;  d = rnd();         s = 4'(rnd()); end
        11:      begin a = A_COUNT; d = rnd();         s = 4'(rnd()) & 4'he; end
        default: begin a = rnd_addr(5); d = rnd_data(a); s = rnd_strb(); end
      endcase
      if (rnd_n(5) == 0) apb_read(a, 3'(rnd()));
      else               apb_write(a, d, s, 3'(rnd()));
      if (rnd_n(4) == 0) idle(rnd_n(3));
      // occasionally use raw consecutive access cycles
      if (rnd_n(16) == 0)
        repeat (1 + rnd_n(4))
          cycle(1, 1, 1, 12'(rnd_n(4) << 2), 32'(rnd_n(4)), rnd_strb(), 3'(rnd()));
      if ((i % 512) == 511) read_all();
    end
    read_all();
  endtask

  // Random traffic with asynchronous resets at random points.
  task automatic t_random_reset(input int unsigned n_ops);
    logic [11:0] a; logic [31:0] d; logic [3:0] s;
    reset_dut();
    for (int unsigned i = 0; i < n_ops; i++) begin
      a = rnd_addr(5);
      d = rnd_data(a);
      s = rnd_strb();
      case (rnd_n(24))
        0: begin
          // reset with random pins held (possibly an active write access)
          PSEL = 1'(rnd()); PENABLE = 1'(rnd()); PWRITE = 1'(rnd());
          PADDR = a; PWDATA = d; PSTRB = s;
          async_reset_pulse(rnd_n(3));
        end
        1: async_reset_while_high(1'(rnd()), 1'(rnd()), 1'(rnd()), a, d, s);
        2, 3, 4, 5, 6: apb_read(a, 3'(rnd()));
        7, 8: idle(1 + rnd_n(5));
        9: cycle(1'(rnd()), 1'(rnd()), 1'(rnd()), a, d, s, 3'(rnd()));
        default: apb_write(a, d, s, 3'(rnd()));
      endcase
      if ((i % 256) == 255) read_all();
    end
    read_all();
  endtask

  // ------------------------------------------------------------------ main --
  task automatic need(input int unsigned n, input int unsigned minimum, input string what);
    if (n < minimum)
      fail($sformatf("coverage goal not met: %s = %0d (minimum %0d)", what, n, minimum));
  endtask

  initial begin
    errors = 0; checks = 0; cycles = 0;
    n_term = 0; n_reload = 0; n_clr = 0; n_slverr = 0; n_wr = 0; n_rd = 0; n_reset = 0;
    n_term_vs_cnt = 0; n_term_vs_clr = 0; n_term_vs_ctrl = 0;
    test_name = "all";
    seed = 1;
    void'($value$plusargs("TEST=%s", test_name));
    void'($value$plusargs("SEED=%d", seed));
    rng = 32'(seed) * 32'h9e37_79b1 ^ 32'h5bd1_e995;
    if (rng == 0) rng = 32'h1234_5678;
    repeat (4) void'(rnd());

    clk = 1'b0; rst_n = 1'b0;
    PSEL = 0; PENABLE = 0; PWRITE = 0; PADDR = 0; PWDATA = 0; PSTRB = 0; PPROT = 0;
    model_reset();
    #1;                                // let the cycle driver reach its wait

    case (1'b1)
      (test_name == "reg_access"):     begin t_reg_access();   need(n_clr, 1, "W1C clears"); end
      (test_name == "count_modes"):    begin t_count_modes();  need(n_term, 10, "terminal events");
                                                need(n_reload, 5, "reloads"); end
      (test_name == "irq_w1c"):        begin t_irq_w1c();      need(n_clr, 5, "W1C clears"); end
      (test_name == "apb_protocol"):   begin t_apb_protocol(); need(n_wr, 20, "writes"); end
      (test_name == "invalid_addr"):   begin t_invalid_addr(); need(n_slverr, 4000, "PSLVERR accesses"); end
      (test_name == "reset_async"):    begin t_reset_async();  need(n_reset, 6, "resets"); end
      (test_name == "same_edge"):      begin t_same_edge();    need(n_term_vs_cnt, 3, "terminal vs COUNT write");
                                                need(n_term_vs_clr, 2, "terminal vs W1C");
                                                need(n_term_vs_ctrl, 4, "terminal vs CTRL write"); end
      (test_name == "random_apb"):     begin t_random_apb(100000);
                              need(n_term, 100, "terminal events");
                              need(n_reload, 50, "reloads");
                              need(n_clr, 50, "W1C clears");
                              need(n_slverr, 100, "PSLVERR accesses"); end
      (test_name == "random_pins"):    begin t_random_pins(400000);
                              need(n_term, 100, "terminal events");
                              need(n_term_vs_cnt, 5, "terminal vs COUNT write");
                              need(n_term_vs_clr, 5, "terminal vs W1C"); end
      (test_name == "random_collide"): begin t_random_collide(100000);
                              need(n_term, 1000, "terminal events");
                              need(n_term_vs_cnt, 50, "terminal vs COUNT write");
                              need(n_term_vs_clr, 50, "terminal vs W1C");
                              need(n_term_vs_ctrl, 50, "terminal vs CTRL write"); end
      (test_name == "random_reset"):   begin t_random_reset(40000);
                              need(n_reset, 100, "resets");
                              need(n_term, 50, "terminal events"); end
      default: fail({"unknown test name: ", test_name});
    endcase

    if (checks == 0) fail("no checks executed");
    $display("TB_STATS test=%s seed=%0d cycles=%0d checks=%0d term=%0d reload=%0d w1c=%0d slverr=%0d wr=%0d rd=%0d resets=%0d term_vs_count=%0d term_vs_w1c=%0d term_vs_ctrl=%0d",
             test_name, seed, cycles, checks, n_term, n_reload, n_clr, n_slverr, n_wr, n_rd,
             n_reset, n_term_vs_cnt, n_term_vs_clr, n_term_vs_ctrl);
    if (errors == 0) begin
      $display("TB_RESULT PASS test=%s seed=%0d", test_name, seed);
      $finish;
    end else begin
      $display("TB_RESULT FAIL test=%s seed=%0d errors=%0d", test_name, seed, errors);
      $fatal(1, "test failed");
    end
  end

  // global watchdog
  initial begin
    #2_000_000_000;
    $display("TB_RESULT FAIL test=%s seed=%0d (watchdog timeout)", test_name, seed);
    $fatal(1, "watchdog");
  end

endmodule
