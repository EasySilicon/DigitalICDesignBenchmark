// -----------------------------------------------------------------------------
// Self-checking testbench for direct_mapped_writeback_cache (T07).
//
// Independent of the public smoke test.  Everything is cycle based: one call
// of cycle() = one clock period.  Inputs are applied while clk is low, all
// handshakes / checks are sampled just before the rising edge.
//
// Models
//   bmem  : the "external" byte memory behind the backend BFM (what the DUT
//           really wrote).
//   gmem  : flat golden byte memory as the CPU sees it (every accepted write
//           applied immediately).  Knows nothing about lines / tags.
//   oracle: 16 abstract cache lines (valid, dirty, tag, 16 bytes) + rmem, the
//           predicted external memory.  Predicts for every accepted request
//           the mandatory backend transactions (order, direction, address,
//           write data) and the CPU response.
//
// Select a test with +TEST=<name>, the seed with +SEED=<n>.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module tb_cache;

  // ------------------------------------------------------------------ DUT
  reg          clk, rst_n;
  reg          req_valid, req_write;
  wire         req_ready;
  reg  [31:0]  req_addr, req_wdata;
  reg  [3:0]   req_wstrb;
  wire         rsp_valid;
  reg          rsp_ready;
  wire [31:0]  rsp_rdata;
  wire         mem_req_valid, mem_req_write;
  reg          mem_req_ready;
  wire [31:0]  mem_req_addr;
  wire [127:0] mem_req_wdata;
  reg          mem_rsp_valid;
  wire         mem_rsp_ready;
  reg  [127:0] mem_rsp_rdata;

  direct_mapped_writeback_cache dut (
    .clk(clk), .rst_n(rst_n),
    .req_valid(req_valid), .req_ready(req_ready), .req_addr(req_addr),
    .req_write(req_write), .req_wdata(req_wdata), .req_wstrb(req_wstrb),
    .rsp_valid(rsp_valid), .rsp_ready(rsp_ready), .rsp_rdata(rsp_rdata),
    .mem_req_valid(mem_req_valid), .mem_req_ready(mem_req_ready),
    .mem_req_write(mem_req_write), .mem_req_addr(mem_req_addr),
    .mem_req_wdata(mem_req_wdata),
    .mem_rsp_valid(mem_rsp_valid), .mem_rsp_ready(mem_rsp_ready),
    .mem_rsp_rdata(mem_rsp_rdata));

  // ------------------------------------------------------------ parameters
  localparam integer NT      = 32;          // number of tags known to the memory model
  localparam integer MEMSZ   = NT * 256;
  localparam integer MAXOPS  = 70000;
  localparam integer TIMEOUT = 3000;        // cycles without any CPU-side handshake

  // ------------------------------------------------------------------ PRNG
  reg [31:0] prng;
  function [31:0] rnd32;
    input dummy;
    begin
      prng = prng ^ (prng << 13);
      prng = prng ^ (prng >> 17);
      prng = prng ^ (prng << 5);
      rnd32 = prng;
    end
  endfunction

  function integer rnd_range;      // 0 .. n-1
    input integer n;
    reg [31:0] r;
    begin
      r = rnd32(0);
      rnd_range = r[30:0] % n;
    end
  endfunction

  function rnd_pct;                // 1 with probability pct/100
    input integer pct;
    begin
      rnd_pct = (rnd_range(100) < pct);
    end
  endfunction

  // -------------------------------------------------------------- memories
  reg [23:0] tags [0:NT-1];
  reg [7:0]  bmem [0:MEMSZ-1];
  reg [7:0]  gmem [0:MEMSZ-1];
  reg [7:0]  rmem [0:MEMSZ-1];

  function integer tag_slot;
    input [23:0] t;
    integer i;
    begin
      tag_slot = -1;
      for (i = 0; i < NT; i = i + 1)
        if (tags[i] == t) tag_slot = i;
    end
  endfunction

  // byte address -> flat memory index (fatal if the tag is unknown)
  function integer mem_index;
    input [31:0] a;
    integer s;
    begin
      s = tag_slot(a[31:8]);
      if (s < 0) begin
        $display("TB_ERROR: address %h is outside the modelled memory", a);
        mem_index = 0;
      end else
        mem_index = s * 256 + a[7:0];
    end
  endfunction

  function [127:0] bmem_line;
    input [31:0] a;
    integer base, i;
    begin
      base = mem_index({a[31:4], 4'h0});
      for (i = 0; i < 16; i = i + 1) bmem_line[8*i +: 8] = bmem[base + i];
    end
  endfunction

  function [127:0] rmem_line;
    input [31:0] a;
    integer base, i;
    begin
      base = mem_index({a[31:4], 4'h0});
      for (i = 0; i < 16; i = i + 1) rmem_line[8*i +: 8] = rmem[base + i];
    end
  endfunction

  // ------------------------------------------------------------ oracle
  reg          ref_valid [0:15];
  reg          ref_dirty [0:15];
  reg  [23:0]  ref_tag   [0:15];
  reg  [127:0] ref_line  [0:15];

  reg          exp_write [0:1];
  reg  [31:0]  exp_addr  [0:1];
  reg  [127:0] exp_data  [0:1];
  integer      exp_cnt, exp_seen;
  reg  [31:0]  exp_rsp;
  reg          exp_hit;

  // ------------------------------------------------------------- op queue
  reg          op_w    [0:MAXOPS-1];
  reg  [31:0]  op_addr [0:MAXOPS-1];
  reg  [31:0]  op_data [0:MAXOPS-1];
  reg  [3:0]   op_strb [0:MAXOPS-1];
  integer      op_cnt, op_sent, op_done;

  // ------------------------------------------------------ stall profile
  integer p_req_gap;      // % chance (per request) of inserting idle cycles
  integer max_req_gap;    // max idle cycles before a request is presented
  integer p_rsp_ready;    // % chance rsp_ready is high in a cycle
  integer p_mem_ready;    // % chance mem_req_ready is high in a cycle
  integer max_mem_delay;  // backend response wait 0..max cycles
  integer p_mem_rsp_hold; // unused spare
  integer same_cycle;     // 1: zero-wait responses appear in the request cycle

  // ----------------------------------------------------------- bookkeeping
  integer errors;
  integer cyc;
  integer gap_left;
  reg     outstanding;
  integer accept_cyc;
  reg     rsp_seen;
  integer idle_watch;

  reg          bk_pending;
  integer      bk_delay;
  reg  [127:0] bk_data;

  reg          prev_rsp_stall;
  reg  [31:0]  prev_rsp_data;
  reg          prev_mreq_stall;
  reg          prev_mreq_write;
  reg  [31:0]  prev_mreq_addr;
  reg  [127:0] prev_mreq_wdata;
  reg          prev_req_stall;

  reg  req_hs, rsp_hs, mreq_hs, mrsp_hs;

  // statistics / coverage
  integer n_req, n_rsp, n_hit, n_miss_clean, n_miss_dirty, n_wr, n_rd;
  integer n_mem_rd, n_mem_wr, n_cpu_rsp_stall, n_mem_req_stall, n_req_stall;
  integer n_blocked_req, max_hit_lat, n_resets, n_same_cycle_rsp, n_abort;
  reg [15:0] strb_seen_hit, strb_seen_miss;

  task automatic err;
    input [8*96-1:0] msg;
    begin
      errors = errors + 1;
      if (errors <= 20)
        $display("TB_ERROR [cycle %0d, t=%0t]: %0s", cyc, $time, msg);
    end
  endtask

  // -------------------------------------------------------------- oracle
  // Called when the DUT accepts a CPU request.
  task automatic predict;
    input         w;
    input [31:0]  a;
    input [31:0]  d;
    input [3:0]   s;
    integer idx, i, base, gi;
    reg [31:0] gword;
    begin
      idx = a[7:4];
      exp_cnt  = 0;
      exp_seen = 0;
      exp_hit  = ref_valid[idx] && (ref_tag[idx] == a[31:8]);
      if (!exp_hit) begin
        if (ref_valid[idx] && ref_dirty[idx]) begin
          exp_write[exp_cnt] = 1'b1;
          exp_addr[exp_cnt]  = {ref_tag[idx], a[7:4], 4'h0};
          exp_data[exp_cnt]  = ref_line[idx];
          exp_cnt = exp_cnt + 1;
          base = mem_index({ref_tag[idx], a[7:4], 4'h0});
          for (i = 0; i < 16; i = i + 1) rmem[base + i] = ref_line[idx][8*i +: 8];
          n_miss_dirty = n_miss_dirty + 1;
        end else
          n_miss_clean = n_miss_clean + 1;
        exp_write[exp_cnt] = 1'b0;
        exp_addr[exp_cnt]  = {a[31:4], 4'h0};
        exp_data[exp_cnt]  = 128'h0;
        exp_cnt = exp_cnt + 1;
        ref_line[idx]  = rmem_line(a);
        ref_tag[idx]   = a[31:8];
        ref_valid[idx] = 1'b1;
        ref_dirty[idx] = 1'b0;
        if (w) strb_seen_miss[s] = 1'b1;
      end else begin
        n_hit = n_hit + 1;
        if (w) strb_seen_hit[s] = 1'b1;
      end

      // flat golden memory (line-structure agnostic)
      gi = mem_index({a[31:2], 2'b00});
      gword = {gmem[gi+3], gmem[gi+2], gmem[gi+1], gmem[gi]};

      if (w) begin
        exp_rsp = 32'h0;
        n_wr = n_wr + 1;
        for (i = 0; i < 4; i = i + 1)
          if (s[i]) begin
            ref_line[idx][32*a[3:2] + 8*i +: 8] = d[8*i +: 8];
            gmem[gi + i] = d[8*i +: 8];
          end
        if (s != 4'h0) ref_dirty[idx] = 1'b1;
      end else begin
        n_rd = n_rd + 1;
        exp_rsp = ref_line[idx][32*a[3:2] +: 32];
        if (exp_rsp !== gword)
          err("oracle line model and flat golden memory disagree (TB self-check)");
      end
    end
  endtask

  // ------------------------------------------------------- backend accept
  task automatic backend_accept;
    integer base, i;
    begin
      if (bk_pending) err("AC-42 backend request accepted while another is outstanding");
      if (mem_req_addr[3:0] !== 4'h0) err("backend address not 16-byte aligned");
      if (^mem_req_addr === 1'bx || mem_req_write === 1'bx) err("X on backend request");
      if (!outstanding || exp_seen >= exp_cnt) begin
        err("unexpected backend request (hit/idle must not access backend)");
        $display("    actual: write=%b addr=%h", mem_req_write, mem_req_addr);
      end else begin
        if (mem_req_write !== exp_write[exp_seen] || mem_req_addr !== exp_addr[exp_seen]) begin
          err("AC-39/40 backend transaction order/direction/address mismatch");
          $display("    expected write=%b addr=%h, actual write=%b addr=%h",
                   exp_write[exp_seen], exp_addr[exp_seen], mem_req_write, mem_req_addr);
        end else if (mem_req_write && mem_req_wdata !== exp_data[exp_seen]) begin
          err("AC-40/41 write-back data mismatch");
          $display("    addr=%h expected=%h actual=%h",
                   mem_req_addr, exp_data[exp_seen], mem_req_wdata);
        end
        exp_seen = exp_seen + 1;
      end
      if (tag_slot(mem_req_addr[31:8]) < 0) begin
        err("backend address outside modelled memory");
        bk_data = {4{rnd32(0)}};
      end else begin
        base = mem_index({mem_req_addr[31:4], 4'h0});
        if (mem_req_write) begin
          n_mem_wr = n_mem_wr + 1;
          for (i = 0; i < 16; i = i + 1) bmem[base + i] = mem_req_wdata[8*i +: 8];
          // data on a write response must be ignored: return garbage
          bk_data = {rnd32(0), rnd32(0), rnd32(0), rnd32(0)};
        end else begin
          n_mem_rd = n_mem_rd + 1;
          bk_data = bmem_line(mem_req_addr);
        end
      end
      bk_pending = 1'b1;
      bk_delay   = rnd_range(max_mem_delay + 1);
    end
  endtask

  // ------------------------------------------------------------ one cycle
  task automatic cycle;
    reg [31:0] g;
    begin
      if (clk !== 1'b0) err("TB clock phase error");

      // ---------------- CPU request driver (clk low) ----------------
      if (!req_valid) begin
        if (op_sent < op_cnt && gap_left == 0) begin
          req_valid = 1'b1;
          req_write = op_w[op_sent];
          req_addr  = op_addr[op_sent];
          req_wdata = op_data[op_sent];
          req_wstrb = op_strb[op_sent];
        end else begin
          if (gap_left > 0 && op_sent < op_cnt) gap_left = gap_left - 1;
          // garbage while idle: the DUT must have latched what it needs
          g = rnd32(0);
          req_write = g[0];
          req_wstrb = g[4:1];
          req_addr  = {rnd32(0)} & 32'hffff_fffc;
          req_wdata = rnd32(0);
        end
      end
      rsp_ready = rnd_pct(p_rsp_ready);

      // ---------------- backend driver ----------------
      mem_req_ready = rnd_pct(p_mem_ready);
      if (bk_pending && !mem_rsp_valid) begin
        if (bk_delay == 0) begin
          mem_rsp_valid = 1'b1;
          mem_rsp_rdata = bk_data;
        end else
          bk_delay = bk_delay - 1;
      end
      if (!mem_rsp_valid)
        mem_rsp_rdata = {rnd32(0), rnd32(0), rnd32(0), rnd32(0)};

      #2;
      mreq_hs = (mem_req_valid === 1'b1) && mem_req_ready;
      if (mreq_hs) begin
        backend_accept;
        // zero-wait response presented in the very cycle of the request
        if (same_cycle && bk_delay == 0) begin
          mem_rsp_valid = 1'b1;
          mem_rsp_rdata = bk_data;
          n_same_cycle_rsp = n_same_cycle_rsp + 1;
        end
      end
      #1;

      // ---------------- sample & check ----------------
      if ((^{req_ready, rsp_valid, mem_req_valid, mem_rsp_ready}) === 1'bx)
        err("X on a control output");
      if (((mem_req_valid === 1'b1) && mem_req_ready) !== mreq_hs)
        err("mem_req_valid changed combinationally with mem_rsp_valid (TB assumption)");

      req_hs  = req_valid && (req_ready === 1'b1);
      rsp_hs  = (rsp_valid === 1'b1) && rsp_ready;
      mrsp_hs = mem_rsp_valid && (mem_rsp_ready === 1'b1);

      if (!rst_n) begin
        if (req_ready !== 1'b0)     err("AC-43 req_ready high during reset");
        if (rsp_valid !== 1'b0)     err("AC-43 rsp_valid high during reset");
        if (mem_req_valid !== 1'b0) err("AC-43 mem_req_valid high during reset");
      end

      // --- stability under back-pressure (AC-42)
      if (prev_rsp_stall && (rsp_valid !== 1'b1 || rsp_rdata !== prev_rsp_data))
        err("AC-42 CPU response changed/dropped while stalled");
      if (prev_mreq_stall && (mem_req_valid !== 1'b1 ||
                              mem_req_write !== prev_mreq_write ||
                              mem_req_addr  !== prev_mreq_addr  ||
                              mem_req_wdata !== prev_mreq_wdata))
        err("AC-42 backend request changed/dropped while stalled");

      // --- backend request with nothing expected (even if stalled)
      if (mem_req_valid === 1'b1 && !mreq_hs && (!outstanding || exp_seen >= exp_cnt))
        err("mem_req_valid asserted with no backend transaction expected");
      if (mem_req_valid === 1'b1 && !mreq_hs && bk_pending)
        err("mem_req_valid asserted while previous backend response outstanding");
      if (mrsp_hs && !bk_pending)
        err("TB: response handshake without pending backend request");

      // --- CPU response
      if (rsp_valid === 1'b1) begin
        if (!outstanding)
          err("rsp_valid without an accepted request (duplicate/spurious response)");
        else begin
          if (!rsp_seen) begin
            rsp_seen = 1'b1;
            if (rsp_rdata !== exp_rsp) begin
              err("AC-38/41 CPU response data mismatch");
              $display("    op %0d: write=%b addr=%h expected=%h actual=%h",
                       op_done, op_w[op_done], op_addr[op_done], exp_rsp, rsp_rdata);
            end
            if (exp_seen != exp_cnt)
              err("AC-39/40 response before all mandatory backend transactions");
            if (bk_pending)
              err("response while a backend response is still outstanding");
            if (exp_hit) begin
              if (cyc - accept_cyc > max_hit_lat) max_hit_lat = cyc - accept_cyc;
              if (cyc - accept_cyc > 2)
                err("AC-43 hit response later than two clocks after accept");
            end
          end
          if (rsp_rdata !== exp_rsp && rsp_hs)
            err("CPU response data wrong at handshake");
        end
      end
      // a hit must respond within two clocks, whatever the backend does
      if (outstanding && exp_hit && !rsp_seen && (cyc - accept_cyc >= 2))
        err("AC-43 hit did not assert rsp_valid within two clocks");

      // --- CPU request accept
      if (req_hs) begin
        if (outstanding)
          err("request accepted before previous response completed");
        if (rsp_valid === 1'b1)
          err("request accepted in the same cycle as a pending response");
        if (!rst_n)
          err("request accepted during reset");
        predict(op_w[op_sent], op_addr[op_sent], op_data[op_sent], op_strb[op_sent]);
        n_req = n_req + 1;
      end
      if (req_valid && !req_hs) begin
        n_req_stall = n_req_stall + 1;
        if (outstanding) n_blocked_req = n_blocked_req + 1;
      end

      // remember for stability checks
      prev_rsp_stall  = (rsp_valid === 1'b1) && !rsp_ready && rst_n;
      prev_rsp_data   = rsp_rdata;
      prev_mreq_stall = (mem_req_valid === 1'b1) && !mem_req_ready && rst_n;
      prev_mreq_write = mem_req_write;
      prev_mreq_addr  = mem_req_addr;
      prev_mreq_wdata = mem_req_wdata;
      if (prev_rsp_stall)  n_cpu_rsp_stall = n_cpu_rsp_stall + 1;
      if (prev_mreq_stall) n_mem_req_stall = n_mem_req_stall + 1;

      // ---------------- clock edge ----------------
      clk = 1'b1;
      #5;
      clk = 1'b0;
      #2;

      // ---------------- post-edge bookkeeping ----------------
      if (rsp_hs && outstanding) begin
        outstanding = 1'b0;
        op_done = op_done + 1;
        n_rsp = n_rsp + 1;
        idle_watch = 0;
      end
      if (req_hs) begin
        req_valid   = 1'b0;
        outstanding = 1'b1;
        rsp_seen    = 1'b0;
        accept_cyc  = cyc;
        op_sent     = op_sent + 1;
        gap_left    = rnd_pct(p_req_gap) ? rnd_range(max_req_gap + 1) : 0;
        idle_watch  = 0;
      end
      if (mrsp_hs) begin
        mem_rsp_valid = 1'b0;
        bk_pending    = 1'b0;
      end
      cyc = cyc + 1;
      idle_watch = idle_watch + 1;
    end
  endtask

  // ------------------------------------------------------------- helpers
  task automatic push_op;
    input         w;
    input [31:0]  a;
    input [31:0]  d;
    input [3:0]   s;
    begin
      if (op_cnt >= MAXOPS) begin
        err("TB op queue overflow");
      end else begin
        op_w[op_cnt]    = w;
        op_addr[op_cnt] = a;
        op_data[op_cnt] = d;
        op_strb[op_cnt] = s;
        op_cnt = op_cnt + 1;
      end
    end
  endtask

  task rd;  input [31:0] a;                          begin push_op(1'b0, a, rnd32(0), rnd32(0)); end endtask
  task wr;  input [31:0] a; input [31:0] d; input [3:0] s; begin push_op(1'b1, a, d, s); end endtask

  function [31:0] mk_addr;
    input integer tslot;
    input integer idx;
    input integer word;
    begin
      mk_addr = {tags[tslot], idx[3:0], word[1:0], 2'b00};
    end
  endfunction

  // ---------------------------------------------------------------------
  // Clock server.  cycle() has exactly one call site (keeps the Verilator
  // model small); the test thread asks the server to run cycles through
  // srv() and sleeps until the command has finished.
  // ---------------------------------------------------------------------
  localparam integer CMD_RUN = 1;    // run until every queued op has completed
  localparam integer CMD_IDLE = 2;   // run <arg> cycles
  localparam integer CMD_UNTIL_RSP  = 3;  // run until a CPU response is pending (max <arg> cycles)
  localparam integer CMD_UNTIL_MREQ = 4;  // run until a backend request is stalled (max <arg> cycles)
  reg     srv_busy;
  integer srv_cmd, srv_arg;

  task automatic srv;
    input integer c;
    input integer a;
    begin
      srv_cmd  = c;
      srv_arg  = a;
      srv_busy = 1'b1;
      wait (srv_busy == 1'b0);
    end
  endtask

  initial begin : clock_server
    reg     stop, more;
    integer n_left;
    srv_busy = 1'b0;
    forever begin
      wait (srv_busy == 1'b1);
      stop   = 1'b0;
      n_left = srv_arg;
      idle_watch = 0;
      more = 1'b1;
      while (more) begin
        if (srv_cmd == CMD_RUN)             more = (op_done < op_cnt) && !stop;
        else if (srv_cmd == CMD_UNTIL_RSP)  more = (n_left > 0) && !(outstanding && rsp_seen);
        else if (srv_cmd == CMD_UNTIL_MREQ) more = (n_left > 0) && !prev_mreq_stall;
        else                                more = (n_left > 0);
        if (more) begin
          cycle;
          n_left = n_left - 1;
          if (srv_cmd == CMD_RUN && idle_watch > TIMEOUT) begin
            err("timeout: no handshake progress");
            stop    = 1'b1;
            op_done = op_cnt;   // abandon the remaining ops
            op_sent = op_cnt;
          end
        end
      end
      srv_busy = 1'b0;
    end
  end

  // run until every queued op has completed, plus one spare idle cycle
  task automatic run_all;
    begin
      srv(CMD_RUN, 0);
      srv(CMD_IDLE, 1);
    end
  endtask

  task automatic idle_cycles;
    input integer n;
    begin
      srv(CMD_IDLE, n);
      if (outstanding) err("TB: idle_cycles ended with a request outstanding");
    end
  endtask

  task automatic set_profile;
    input integer p;
    begin
      same_cycle = 0;
      case (p)
        0: begin p_req_gap = 0;  max_req_gap = 0;  p_rsp_ready = 100; p_mem_ready = 100; max_mem_delay = 0; end
        1: begin p_req_gap = 30; max_req_gap = 3;  p_rsp_ready = 70;  p_mem_ready = 70;  max_mem_delay = 3; end
        2: begin p_req_gap = 80; max_req_gap = 9;  p_rsp_ready = 15;  p_mem_ready = 100; max_mem_delay = 0; end
        3: begin p_req_gap = 0;  max_req_gap = 0;  p_rsp_ready = 100; p_mem_ready = 15;  max_mem_delay = 7; end
        4: begin p_req_gap = 60; max_req_gap = 6;  p_rsp_ready = 25;  p_mem_ready = 25;  max_mem_delay = 7; end
        5: begin p_req_gap = 10; max_req_gap = 2;  p_rsp_ready = 90;  p_mem_ready = 90;  max_mem_delay = 1; same_cycle = 1; end
        6: begin p_req_gap = 0;  max_req_gap = 0;  p_rsp_ready = 50;  p_mem_ready = 100; max_mem_delay = 7; end
        default: begin p_req_gap = 50; max_req_gap = 4; p_rsp_ready = 50; p_mem_ready = 50; max_mem_delay = 7; same_cycle = 1; end
      endcase
    end
  endtask

  // Asynchronous reset while idle.
  //   in_high   : assert while clk is high (else while clk is low)
  //   ncycles   : clock cycles with reset held (0 = pulse without any edge)
  //   rel_high  : release while clk is high
  task automatic do_reset;
    input         in_high;
    input integer ncycles;
    input         rel_high;
    integer i, k;
    begin
      // legal only when idle: nothing accepted-but-unanswered, no backend
      // transaction in flight, no request currently presented.  (Requests
      // still queued in the TB are presented while reset is held.)
      if (outstanding || bk_pending || op_done != op_sent || req_valid)
        err("TB: reset requested while not idle");
      n_resets = n_resets + 1;
      if (in_high) begin
        clk = 1'b1; #2;            // idle edge: no request, nothing pending
        rst_n = 1'b0; #1;
        if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0 || req_ready !== 1'b0)
          err("AC-43 outputs not cleared immediately on reset assertion");
        #2; clk = 1'b0; #2;
      end else begin
        #1; rst_n = 1'b0; #1;
        if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0 || req_ready !== 1'b0)
          err("AC-43 outputs not cleared immediately on reset assertion");
        #1;
      end
      // oracle: every line invalid, dirty data that was not written back is lost
      for (k = 0; k < 16; k = k + 1) begin
        ref_valid[k] = 1'b0;
        ref_dirty[k] = 1'b0;
      end
      for (k = 0; k < MEMSZ; k = k + 1) begin
        if (rmem[k] !== bmem[k]) begin
          if (errors == 0) $display("    rmem/bmem differ at %0d", k);
          err("predicted and actual external memory differ at reset");
        end
        gmem[k] = bmem[k];
      end
      // clock keeps running in reset; a request may be pending at the port
      srv(CMD_IDLE, ncycles);
      if (rel_high) begin
        // rising edge with reset still asserted, then release in the high phase
        clk = 1'b1; #2;
        rst_n = 1'b1; #1;
        if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0)
          err("AC-43 activity caused by reset release");
        #2; clk = 1'b0; #2;
      end else begin
        #1; rst_n = 1'b1; #1;
        if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0)
          err("AC-43 activity caused by reset release");
      end
      if (outstanding) err("AC-43 request accepted during reset / by reset release");
    end
  endtask

  // Robustness beyond the "reset only when idle" rule: asynchronous reset while
  // a CPU response or a (not yet accepted) backend request is stalled.  No
  // backend transaction may be in flight.  Valid outputs must drop at once,
  // the interrupted request is abandoned, every line is invalid afterwards.
  task automatic abort_reset;
    integer k;
    begin
      if (bk_pending || mem_rsp_valid)
        err("TB: abort_reset with a backend transaction in flight");
      n_resets = n_resets + 1;
      #1; rst_n = 1'b0; #1;
      if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0 || req_ready !== 1'b0 ||
          mem_rsp_ready !== 1'b0)
        err("AC-43 valid/ready outputs not cleared immediately by mid-operation reset");
      #1;
      if (outstanding) begin
        outstanding = 1'b0;
        n_abort = n_abort + 1;
      end
      req_valid = 1'b0;
      op_sent = op_cnt;
      op_done = op_cnt;
      exp_cnt = 0; exp_seen = 0; exp_hit = 1'b0;
      prev_rsp_stall = 1'b0; prev_mreq_stall = 1'b0;
      for (k = 0; k < 16; k = k + 1) begin
        ref_valid[k] = 1'b0;
        ref_dirty[k] = 1'b0;
      end
      // whatever was not written back (including a predicted but never
      // accepted write-back) is lost: resynchronise both models
      for (k = 0; k < MEMSZ; k = k + 1) begin
        gmem[k] = bmem[k];
        rmem[k] = bmem[k];
      end
      srv(CMD_IDLE, 2);
      #1; rst_n = 1'b1; #1;
      if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0)
        err("AC-43 activity caused by reset release");
    end
  endtask

  // Evict every dirty line by a conflicting read at every index, then compare
  // the external memory with the golden CPU view byte by byte.
  task automatic flush_and_compare;
    integer idx, k, t, nbad;
    begin
      for (idx = 0; idx < 16; idx = idx + 1) begin
        t = 0;
        if (ref_valid[idx] && ref_tag[idx] == tags[0]) t = 1;
        rd(mk_addr(t, idx, rnd_range(4)));
      end
      run_all;
      idle_cycles(3);
      for (idx = 0; idx < 16; idx = idx + 1)
        if (ref_dirty[idx]) err("TB: line still dirty after flush");
      nbad = 0;
      for (k = 0; k < MEMSZ; k = k + 1) begin
        if (bmem[k] !== gmem[k] || bmem[k] !== rmem[k]) begin
          nbad = nbad + 1;
          if (nbad <= 4)
            $display("    mem[tag %h + %0d]: dut=%h golden=%h predicted=%h",
                     tags[k / 256], k % 256, bmem[k], gmem[k], rmem[k]);
        end
      end
      if (nbad != 0) err("AC-41 final external memory mismatch");
    end
  endtask

  // ------------------------------------------------------- random traffic
  // ntags : number of distinct tags used, nops : number of requests
  task automatic random_ops;
    input integer nops;
    input integer ntags;
    input integer tag_base;
    input integer wr_pct;
    integer i, t, idx, word, last_t, last_idx, sel;
    reg [3:0] s;
    reg [31:0] a;
    begin
      last_t = tag_base; last_idx = 0;
      for (i = 0; i < nops; i = i + 1) begin
        sel = rnd_range(100);
        if (sel < 45) begin               // same line as before (hits)
          t = last_t; idx = last_idx;
        end else if (sel < 65) begin      // same index, other tag (conflict)
          t = tag_base + rnd_range(ntags); idx = last_idx;
        end else begin
          t = tag_base + rnd_range(ntags); idx = rnd_range(16);
        end
        word = rnd_range(4);
        a = mk_addr(t, idx, word);
        sel = rnd_range(10);
        if (sel == 0)      s = 4'h0;
        else if (sel < 3)  s = 4'hf;
        else               s = rnd_range(16);
        if (rnd_pct(wr_pct)) wr(a, rnd32(0), s);
        else                 push_op(1'b0, a, rnd32(0), s);   // strobes ignored on reads
        last_t = t; last_idx = idx;
      end
    end
  endtask

  // ------------------------------------------------------------- tests
  integer seed;
  reg [8*32-1:0] test_name;
  integer i, j, k, t;

  task init_all;
    begin
      prng = seed;
      if (prng == 0) prng = 32'h1234_5678;
      prng = prng ^ 32'h9e37_79b9;
      if (prng == 0) prng = 32'hdead_beef;
      for (i = 0; i < 8; i = i + 1) k = rnd32(0);

      // tag table: 0, all-ones, every single-bit tag, plus random ones
      tags[0] = 24'h000000;
      tags[1] = 24'hffffff;
      for (i = 0; i < 24; i = i + 1) tags[2 + i] = 24'h1 << i;
      for (i = 26; i < NT; i = i + 1) begin
        tags[i] = rnd32(0);
        while (tag_slot_before(tags[i], i) >= 0) tags[i] = rnd32(0);
      end
      for (i = 0; i < MEMSZ; i = i + 1) begin
        bmem[i] = rnd32(0);
        gmem[i] = bmem[i];
        rmem[i] = bmem[i];
      end
      for (i = 0; i < 16; i = i + 1) begin
        ref_valid[i] = 1'b0; ref_dirty[i] = 1'b0; ref_tag[i] = 24'h0; ref_line[i] = 128'h0;
      end
      errors = 0; cyc = 0; gap_left = 0; outstanding = 1'b0; rsp_seen = 1'b0;
      accept_cyc = 0; idle_watch = 0;
      bk_pending = 1'b0; bk_delay = 0; bk_data = 128'h0;
      prev_rsp_stall = 1'b0; prev_mreq_stall = 1'b0; prev_req_stall = 1'b0;
      prev_rsp_data = 0; prev_mreq_write = 0; prev_mreq_addr = 0; prev_mreq_wdata = 0;
      exp_cnt = 0; exp_seen = 0; exp_rsp = 0; exp_hit = 1'b0;
      op_cnt = 0; op_sent = 0; op_done = 0;
      n_req = 0; n_rsp = 0; n_hit = 0; n_miss_clean = 0; n_miss_dirty = 0; n_wr = 0; n_rd = 0;
      n_mem_rd = 0; n_mem_wr = 0; n_cpu_rsp_stall = 0; n_mem_req_stall = 0; n_req_stall = 0;
      n_blocked_req = 0; max_hit_lat = 0; n_resets = 0; n_same_cycle_rsp = 0; n_abort = 0;
      strb_seen_hit = 16'h0; strb_seen_miss = 16'h0;
      set_profile(1);

      clk = 1'b0; rst_n = 1'b1;
      req_valid = 1'b0; req_write = 1'b0; req_addr = 32'h0; req_wdata = 32'h0; req_wstrb = 4'h0;
      rsp_ready = 1'b0; mem_req_ready = 1'b0; mem_rsp_valid = 1'b0; mem_rsp_rdata = 128'h0;
    end
  endtask

  function integer tag_slot_before;
    input [23:0] tg;
    input integer n;
    integer q;
    begin
      tag_slot_before = -1;
      for (q = 0; q < n; q = q + 1)
        if (tags[q] == tg) tag_slot_before = q;
    end
  endfunction

  // power-up: asynchronous reset asserted with no clock edge at all
  task automatic power_up;
    begin
      #1; rst_n = 1'b0; #1;
      if (rsp_valid !== 1'b0 || mem_req_valid !== 1'b0 || req_ready !== 1'b0)
        err("AC-43 outputs not idle after power-up reset assertion (no clock)");
      #1;
      srv(CMD_IDLE, 2);
      #1; rst_n = 1'b1; #1;
    end
  endtask

  // ---- AC-38: cold start, same-line reads/writes, hits without backend ----
  task test_ac38;
    begin
      for (j = 0; j < 8; j = j + 1) begin
        set_profile(j % 3);
        for (i = 0; i < 16; i = i + 1) begin
          t = (j * 5 + i) % NT;
          rd(mk_addr(t, i, 0));                 // miss (cold or conflict)
          rd(mk_addr(t, i, 1));                 // hits from here on
          wr(mk_addr(t, i, 2), rnd32(0), 4'hf);
          rd(mk_addr(t, i, 2));
          wr(mk_addr(t, i, 0), rnd32(0), 4'hf);
          wr(mk_addr(t, i, 3), rnd32(0), 4'b0110);
          rd(mk_addr(t, i, 3));
          rd(mk_addr(t, i, 0));
          rd(mk_addr(t, i, 1));
          wr(mk_addr(t, i, 1), rnd32(0), 4'b1001);
          rd(mk_addr(t, i, 1));
          rd(mk_addr(t, i, 2));
        end
        run_all;
        // revisit every line: all hits
        for (i = 0; i < 16; i = i + 1)
          for (k = 0; k < 4; k = k + 1) rd(mk_addr(t - 15 + i < 0 ? (t - 15 + i + NT) : (t - 15 + i), i, k));
        k = n_mem_rd + n_mem_wr;
        run_all;
        if (n_mem_rd + n_mem_wr != k) err("AC-38 backend traffic during warm hits");
      end
    end
  endtask

  // ---- AC-39: cold misses and clean replacement ----
  task test_ac39;
    begin
      for (j = 0; j < 3; j = j + 1) begin
        set_profile(j == 0 ? 0 : (j == 1 ? 3 : 5));
        // every tag (incl. all single-bit tags) at every index, clean lines only
        for (t = 0; t < NT; t = t + 1)
          for (i = 0; i < 16; i = i + 1) begin
            rd(mk_addr(t, i, rnd_range(4)));
            rd(mk_addr(t, i, rnd_range(4)));
          end
        // ping-pong between two tags on one index
        for (k = 0; k < 40; k = k + 1) rd(mk_addr(2 + (k % 2) * 23, 5, k % 4));
        // same tag, walking index (index decode)
        for (k = 0; k < 64; k = k + 1) rd(mk_addr(27, (k * 7) % 16, k % 4));
        run_all;
        if (n_mem_wr != 0) err("AC-39 write-back issued for clean lines");
      end
    end
  endtask

  // ---- AC-40: dirty conflict eviction ----
  task test_ac40;
    begin
      for (j = 0; j < 4; j = j + 1) begin
        set_profile(j == 0 ? 0 : (j == 1 ? 1 : (j == 2 ? 4 : 5)));
        for (i = 0; i < 16; i = i + 1) begin
          t = 2 + ((i + j * 6) % 24);
          wr(mk_addr(t, i, (i + j) % 4), rnd32(0), 4'hf);     // write miss / allocate
          wr(mk_addr(t, i, (i + j + 1) % 4), rnd32(0), 4'b0011);
          rd(mk_addr((t + 1) % NT, i, 0));                    // dirty conflict: WB then refill
          rd(mk_addr(t, i, (i + j) % 4));                     // clean conflict, data persisted
          rd(mk_addr(t, i, (i + j + 1) % 4));
          wr(mk_addr(t, i, 3), rnd32(0), 4'b1000);            // dirty again
          wr(mk_addr(0, i, 1), rnd32(0), 4'b0100);            // write miss on dirty victim
          wr(mk_addr(1, i, 2), rnd32(0), 4'hf);               // again
          rd(mk_addr(t, i, 3));
        end
        run_all;
      end
    end
  endtask

  // ---- AC-41: strobes, write allocation, consecutive partial writes ----
  task test_ac41;
    reg [31:0] a;
    begin
      for (j = 0; j < 3; j = j + 1) begin
        set_profile(j == 0 ? 0 : (j == 1 ? 1 : 4));
        // all strobes x all words as hits
        for (k = 0; k < 4; k = k + 1) begin
          rd(mk_addr(3, 9, 0));
          for (i = 0; i < 16; i = i + 1) begin
            wr(mk_addr(3, 9, k), rnd32(0), i[3:0]);
            rd(mk_addr(3, 9, k));
          end
        end
        // all strobes x all words as write misses on cold/clean victims
        for (k = 0; k < 4; k = k + 1)
          for (i = 0; i < 16; i = i + 1) begin
            a = mk_addr(4 + k + j, i, k);
            wr(a, rnd32(0), i[3:0]);
            rd(a);
            rd(a ^ 32'h4);
          end
        // all strobes as write misses on dirty victims (same index, alternating tags)
        for (k = 0; k < 4; k = k + 1)
          for (i = 0; i < 16; i = i + 1) begin
            wr(mk_addr(10 + (i % 2), 6, k), rnd32(0), i[3:0]);
            wr(mk_addr(10 + (i % 2), 6, (k + 1) % 4), rnd32(0), 4'hf);
          end
        // consecutive partial writes building up words byte by byte
        for (i = 0; i < 16; i = i + 1) begin
          a = mk_addr(20, i, i % 4);
          wr(a, rnd32(0), 4'b0001);
          wr(a, rnd32(0), 4'b0010);
          wr(a, rnd32(0), 4'b0100);
          wr(a, rnd32(0), 4'b1000);
          wr(a, rnd32(0), 4'b0101);
          wr(a, rnd32(0), 4'b1010);
          rd(a);
        end
        // zero-strobe write miss allocates but must stay clean
        for (i = 0; i < 16; i = i + 1) begin
          wr(mk_addr(22, i, 1), rnd32(0), 4'h0);
          rd(mk_addr(22, i, 1));
          rd(mk_addr(23, i, 1));       // no write-back expected
        end
        run_all;
        flush_and_compare;
      end
      if (strb_seen_hit !== 16'hffff || strb_seen_miss !== 16'hffff)
        err("TB coverage: not all WSTRB combinations exercised as hit and miss");
    end
  endtask

  // ---- AC-42: independent stalls on every channel ----
  task test_ac42;
    begin
      // one channel stalled at a time, then everything together
      set_profile(0); p_rsp_ready = 10;                         random_ops(400, 3, 2, 50); run_all;
      set_profile(0); p_mem_ready = 10;                         random_ops(400, 3, 5, 50); run_all;
      set_profile(0); max_mem_delay = 7;                        random_ops(400, 3, 8, 50); run_all;
      set_profile(0); p_req_gap = 90; max_req_gap = 12;         random_ops(400, 3, 11, 50); run_all;
      set_profile(4);                                           random_ops(600, 4, 14, 50); run_all;
      set_profile(7);                                           random_ops(600, 4, 18, 50); run_all;
      set_profile(5);                                           random_ops(600, 2, 22, 60); run_all;
      if (n_cpu_rsp_stall == 0 || n_mem_req_stall == 0 || n_blocked_req == 0 || n_same_cycle_rsp == 0)
        err("TB coverage: back-pressure scenarios not exercised");
    end
  endtask

  // ---- AC-43: asynchronous reset, discard of dirty data, hit latency ----
  task test_ac43;
    begin
      for (j = 0; j < 12; j = j + 1) begin
        set_profile(j % 2);
        // warm up: make every line valid, most of them dirty
        for (i = 0; i < 16; i = i + 1) begin
          rd(mk_addr(j % 4, i, 0));
          if (i % 3 != 0) wr(mk_addr(j % 4, i, i % 4), rnd32(0), 4'hf);
          wr(mk_addr(j % 4, i, (i + 1) % 4), rnd32(0), i[3:0]);
        end
        run_all;
        // warm hits: no backend traffic, latency checked by the scoreboard
        k = n_mem_rd + n_mem_wr;
        for (i = 0; i < 16; i = i + 1) rd(mk_addr(j % 4, i, i % 4));
        run_all;
        if (n_mem_rd + n_mem_wr != k) err("AC-43 backend traffic during warm hits");

        if (j >= 8) begin
          // persistence variant: evict dirty lines first, then reset
          flush_and_compare;
        end
        case (j % 4)
          0: do_reset(1'b0, 2, 1'b0);
          1: do_reset(1'b1, 3, 1'b1);
          2: do_reset(1'b0, 0, 1'b0);     // pulse without any clock edge
          3: begin
               // request already waiting at the port while reset is held
               rd(mk_addr(j % 4, 3, 1));
               gap_left = 0;
               do_reset(1'b1, 4, 1'b0);
             end
        endcase
        // after reset every line must miss and return external memory data
        k = n_mem_rd;
        t = op_cnt - op_done;            // request queued across the reset (0 or 1)
        for (i = 0; i < 16; i = i + 1) begin
          rd(mk_addr(j % 4, i, i % 4));
          rd(mk_addr(j % 4, i, (i + 1) % 4));
        end
        run_all;
        if (n_mem_rd - k != 16) err("AC-43 not every line missed exactly once after reset");
        if (n_hit == 0) err("TB: no hits seen");
      end
      if (max_hit_lat > 2) err("AC-43 hit latency above two clocks");

      // reset while a response / backend request is stalled (see abort_reset)
      for (j = 0; j < 12; j = j + 1) begin
        set_profile(0);
        for (i = 0; i < 8; i = i + 1) wr(mk_addr(1, i, i % 4), rnd32(0), 4'hf);
        run_all;
        if (j % 2 == 0) begin
          p_rsp_ready = 0;
          case ((j / 2) % 3)
            0: wr(mk_addr(1, 3, 2), rnd32(0), 4'b0011);   // write hit, response stalled
            1: rd(mk_addr(2, 5, 1));                      // dirty miss completed, response stalled
            2: rd(mk_addr(1, 6, 2));                      // read hit, response stalled
          endcase
          srv(CMD_UNTIL_RSP, 300);
          if (!(outstanding && rsp_seen)) err("TB: stalled response not reached");
        end else begin
          p_mem_ready = 0;
          case ((j / 2) % 3)
            0: rd(mk_addr(2, 7, 0));                      // write-back request stalled
            1: rd(mk_addr(2, 12, 0));                     // refill request stalled (cold line)
            2: wr(mk_addr(3, 2, 1), rnd32(0), 4'b1100);   // write miss, write-back stalled
          endcase
          srv(CMD_UNTIL_MREQ, 300);
          if (!prev_mreq_stall) err("TB: stalled backend request not reached");
        end
        abort_reset;
        set_profile(1);
        k = n_mem_rd;
        for (i = 0; i < 16; i = i + 1) begin
          rd(mk_addr(1, i, i % 4));
          rd(mk_addr(1, i, (i + 2) % 4));
        end
        run_all;
        if (n_mem_rd - k != 16) err("AC-43 not every line missed exactly once after mid-operation reset");
      end
      if (n_abort != 12) err("TB coverage: mid-operation resets not exercised");
    end
  endtask

  // ---- randomized regression ----
  task test_random;
    input integer profile;
    input integer rounds;
    begin
      for (j = 0; j < rounds; j = j + 1) begin
        if (profile < 0) set_profile(rnd_range(8));
        else             set_profile(profile);
        random_ops(1500 + rnd_range(1000), 2 + rnd_range(5), rnd_range(NT - 7), 30 + rnd_range(50));
        run_all;
        if (rnd_pct(40)) begin
          // occasional reset between rounds (with or without flushing first)
          if (rnd_pct(50)) flush_and_compare;
          do_reset(rnd_pct(50), rnd_range(4), rnd_pct(50));
        end
      end
    end
  endtask

  // ------------------------------------------------------------- main
  initial begin
    seed = 1;
    test_name = "smoke";
    if (!$value$plusargs("SEED=%d", seed)) seed = 1;
    if (!$value$plusargs("TEST=%s", test_name)) test_name = "smoke";
    init_all;
    power_up;

    if      (test_name == "ac38_hits")          test_ac38;
    else if (test_name == "ac39_clean_miss")    test_ac39;
    else if (test_name == "ac40_dirty_evict")   test_ac40;
    else if (test_name == "ac41_strobes")       test_ac41;
    else if (test_name == "ac42_backpressure")  test_ac42;
    else if (test_name == "ac43_reset_latency") test_ac43;
    else if (test_name == "random_nostall")     test_random(0, 8);
    else if (test_name == "random_mild")        test_random(1, 8);
    else if (test_name == "random_cpu_stall")   test_random(2, 6);
    else if (test_name == "random_mem_stall")   test_random(3, 6);
    else if (test_name == "random_all_stall")   test_random(4, 6);
    else if (test_name == "random_same_cycle")  test_random(5, 8);
    else if (test_name == "random_mixed")       test_random(-1, 12);
    else if (test_name == "smoke") begin
      rd(mk_addr(0, 0, 0)); wr(mk_addr(0, 0, 1), 32'hcafe_f00d, 4'hf); rd(mk_addr(0, 0, 1));
      rd(mk_addr(1, 0, 1)); rd(mk_addr(0, 0, 1));
      run_all;
    end else begin
      $display("TB_ERROR: unknown test '%0s'", test_name);
      errors = errors + 1;
    end

    // every test ends with: all responses complete, dirty lines evicted,
    // external memory compared byte by byte
    flush_and_compare;
    idle_cycles(4);

    if (n_req != n_rsp + n_abort || op_done != op_cnt)
      err("request/response count mismatch");

    $display("STATS test=%0s seed=%0d cycles=%0d req=%0d rsp=%0d rd=%0d wr=%0d hit=%0d miss_clean=%0d miss_dirty=%0d mem_rd=%0d mem_wr=%0d",
             test_name, seed, cyc, n_req, n_rsp, n_rd, n_wr, n_hit, n_miss_clean, n_miss_dirty, n_mem_rd, n_mem_wr);
    $display("STATS rsp_stall_cycles=%0d mem_req_stall_cycles=%0d req_wait_cycles=%0d req_blocked_by_outstanding=%0d same_cycle_rsp=%0d resets=%0d aborted_by_reset=%0d max_hit_latency=%0d",
             n_cpu_rsp_stall, n_mem_req_stall, n_req_stall, n_blocked_req, n_same_cycle_rsp, n_resets, n_abort, max_hit_lat);
    if (errors == 0) $display("TEST_PASS %0s seed=%0d", test_name, seed);
    else             $display("TEST_FAIL %0s seed=%0d errors=%0d", test_name, seed, errors);
    $finish;
  end

endmodule
