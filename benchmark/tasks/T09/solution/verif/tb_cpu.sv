// Self-checking bus-level harness for the T09 CPU (candidate-written).
//
// Uses only the fixed top-level ports.  It models the instruction memory and
// the valid/ready data bus (with programmable or random waits), enforces the
// bus protocol and emits a text trace that verif/run_tests.py compares with
// the independent reference model in verif/rvmodel.py.
//
// Plusargs:
//   +IMAGE=<hex>      word image for $readmemh (required)
//   +TRACE=<file>     trace output (required)
//   +MEMOUT=<file>    final memory dump (optional)
//   +MAX_CYCLES=<n>   timeout
//   +SEED=<n>         seed of the wait generator
//   +RESP=<n>         fixed response cycles 1..8, 0 = random 1..8
//   +READY=<n>        fixed ready delay from first valid, -1 = random
//   +RESET_AT=<n>     inject an asynchronous reset once at cycle n (-1 = never)
//   +RESET_PHASE=<n>  0: assert while clk low, 1: assert while clk high,
//                     2: assert and release between two edges (no clock in reset)
//   +FTRACE=1         also log every instruction fetch
`timescale 1ns/1ps

module tb_cpu;
  localparam [31:0] BASE   = 32'h8000_0000;
  localparam [31:0] TOHOST = 32'h8003_f000;
  localparam integer WORDS = 65536;

  reg         clk, rst_n;
  wire        imem_valid;
  wire [31:0] imem_addr;
  reg  [31:0] imem_rdata;
  wire        dmem_req_valid, dmem_req_write;
  reg         dmem_req_ready;
  wire [31:0] dmem_req_addr, dmem_req_wdata;
  wire [3:0]  dmem_req_wstrb;
  reg         dmem_rsp_valid;
  wire        dmem_rsp_ready;
  reg  [31:0] dmem_rsp_rdata;
  reg         dmem_rsp_err;
  wire        commit_valid, trap_valid;
  wire [31:0] commit_pc, commit_insn, commit_wdata;
  wire [4:0]  commit_rd;
  wire [31:0] commit_mem_addr, commit_mem_wdata;
  wire [3:0]  commit_mem_wstrb;
  wire [31:0] trap_pc, trap_cause, trap_tval;

  rv32i_five_stage_cpu dut (
    .clk(clk), .rst_n(rst_n),
    .imem_valid(imem_valid), .imem_addr(imem_addr), .imem_rdata(imem_rdata),
    .dmem_req_valid(dmem_req_valid), .dmem_req_ready(dmem_req_ready),
    .dmem_req_write(dmem_req_write), .dmem_req_addr(dmem_req_addr),
    .dmem_req_wdata(dmem_req_wdata), .dmem_req_wstrb(dmem_req_wstrb),
    .dmem_rsp_valid(dmem_rsp_valid), .dmem_rsp_ready(dmem_rsp_ready),
    .dmem_rsp_rdata(dmem_rsp_rdata), .dmem_rsp_err(dmem_rsp_err),
    .commit_valid(commit_valid), .commit_pc(commit_pc), .commit_insn(commit_insn),
    .commit_rd(commit_rd), .commit_wdata(commit_wdata),
    .commit_mem_addr(commit_mem_addr), .commit_mem_wstrb(commit_mem_wstrb),
    .commit_mem_wdata(commit_mem_wdata),
    .trap_valid(trap_valid), .trap_pc(trap_pc), .trap_cause(trap_cause),
    .trap_tval(trap_tval));

  reg [31:0] mem [0:WORDS-1];
  reg [1023:0] image_file, trace_file, memout_file;
  integer fd, max_cycles, seed, resp_cfg, ready_cfg, reset_at, reset_phase, ftrace;
  integer cycle, errors, i;
  reg [31:0] rng;

  // bus state
  reg        pending, pend_err;
  reg [31:0] pend_data;
  integer    resp_cnt, ready_cnt;
  reg        req_seen, held;
  reg [31:0] held_addr, held_wdata;
  reg [3:0]  held_strb;
  reg        held_write;
  reg [31:0] host_value;
  reg        host_written, host_committed;
  // store queue (accepted, non-faulting writes awaiting their commit)
  reg [31:0] sq_addr [0:15];
  reg [31:0] sq_data [0:15];
  reg [3:0]  sq_strb [0:15];
  integer    sq_head, sq_tail;
  reg        fetch_pending;
  reg [31:0] next_insn;
  reg        accepted, rsp_taken, err_now;
  reg        have_memout;

  function [31:0] next_rand;
    input dummy;
    begin
      rng = rng ^ (rng << 13);
      rng = rng ^ (rng >> 17);
      rng = rng ^ (rng << 5);
      next_rand = rng;
    end
  endfunction

  function in_image;
    input [31:0] addr;
    begin
      in_image = (addr >= BASE) && (addr <= BASE + 4*WORDS - 4);
    end
  endfunction

  task fail;
    input [8*64-1:0] msg;
    begin
      errors = errors + 1;
      $fdisplay(fd, "E %0d %0s", cycle, msg);
      $display("TB_ERROR cycle=%0d %0s", cycle, msg);
    end
  endtask

  task bus_clear;
    begin
      pending = 0; pend_err = 0; pend_data = 0; resp_cnt = 0; ready_cnt = 0;
      req_seen = 0; held = 0; host_value = 0; host_written = 0; host_committed = 0;
      sq_head = 0; sq_tail = 0; fetch_pending = 0;
      for (i = 0; i < WORDS; i = i + 1) mem[i] = 32'h0;
      $readmemh(image_file, mem);
    end
  endtask

  // One clock cycle.  Inputs are applied in the low phase, requests are
  // sampled just before the rising edge, observation happens after it.
  task step;
    integer lane;
    reg [31:0] r;
    begin
      dmem_rsp_valid = pending && (resp_cnt == 0);
      if (dmem_rsp_valid) begin
        dmem_rsp_rdata = pend_data;
        dmem_rsp_err   = pend_err;
      end else begin
        dmem_rsp_rdata = next_rand(0);     // junk while not valid
        r = next_rand(0);
        dmem_rsp_err   = r[7];
      end
      #1;
      if (rst_n && dmem_req_valid && !req_seen) begin
        req_seen = 1;
        if (ready_cfg >= 0) ready_cnt = ready_cfg;
        else begin r = next_rand(0); ready_cnt = (r[9:8] == 0) ? r[3:2] : 0; end
      end
      if (ready_cfg >= 0) dmem_req_ready = req_seen ? (ready_cnt == 0) : (ready_cfg == 0);
      else begin
        r = next_rand(0);
        dmem_req_ready = req_seen ? (ready_cnt == 0) : r[4];
      end
      #1;
      // ---- pre-edge sampling
      if (rst_n && imem_valid) begin
        if (imem_addr[1:0] != 0) fail("unaligned instruction fetch");
        if (!in_image(imem_addr)) begin
          fail("instruction fetch outside image");
          next_insn = 32'h0000_0013;
        end else next_insn = mem[(imem_addr - BASE) >> 2];
        if (ftrace != 0) $fdisplay(fd, "F %0d %08x", cycle, imem_addr);
      end else begin
        next_insn = next_rand(0);          // unchecked data: return junk
      end
      if (rst_n && pending && dmem_req_valid) fail("request while a transaction is outstanding");
      if (held && rst_n && (!dmem_req_valid || dmem_req_addr !== held_addr ||
                            dmem_req_write !== held_write || dmem_req_wstrb !== held_strb ||
                            (held_write && dmem_req_wdata !== held_wdata)))
        fail("request changed or withdrawn under backpressure");
      held = rst_n && dmem_req_valid && !dmem_req_ready;
      if (held) begin
        held_addr = dmem_req_addr; held_write = dmem_req_write;
        held_strb = dmem_req_wstrb; held_wdata = dmem_req_wdata;
      end
      accepted  = rst_n && dmem_req_valid && dmem_req_ready && !pending;
      rsp_taken = rst_n && dmem_rsp_valid && dmem_rsp_ready;
      if (rst_n && dmem_rsp_ready === 1'bx) fail("dmem_rsp_ready is X");
      if (rst_n && dmem_req_valid === 1'bx) fail("dmem_req_valid is X");
      if (accepted) begin
        if (^{dmem_req_addr, dmem_req_write} === 1'bx) fail("X on accepted request");
        if (dmem_req_addr[1:0] != 0) fail("unaligned bus address");
        err_now = !in_image(dmem_req_addr) && dmem_req_addr != TOHOST;
        if (dmem_req_write && dmem_req_wstrb == 0) fail("store with zero strobes");
        if (dmem_req_write && ^{dmem_req_wdata, dmem_req_wstrb} === 1'bx) fail("X on store data");
        $fdisplay(fd, "B %0d %0d %08x %x %08x %0d", cycle, dmem_req_write, dmem_req_addr,
                  dmem_req_write ? dmem_req_wstrb : 4'h0,
                  dmem_req_write ? dmem_req_wdata : 32'h0, err_now);
        pend_err  = err_now;
        pend_data = err_now ? next_rand(0) :
                    (dmem_req_addr == TOHOST) ? host_value : mem[(dmem_req_addr - BASE) >> 2];
        if (dmem_req_write && !err_now) begin
          sq_addr[sq_tail[3:0]] = dmem_req_addr;
          sq_data[sq_tail[3:0]] = dmem_req_wdata;
          sq_strb[sq_tail[3:0]] = dmem_req_wstrb;
          sq_tail = sq_tail + 1;
          if (dmem_req_addr == TOHOST) begin
            if (dmem_req_wstrb != 4'hf) fail("partial tohost write");
            host_value = dmem_req_wdata;
            if (host_value != 0) host_written = 1;
          end else begin
            for (lane = 0; lane < 4; lane = lane + 1)
              if (dmem_req_wstrb[lane])
                mem[(dmem_req_addr - BASE) >> 2][8*lane +: 8] = dmem_req_wdata[8*lane +: 8];
          end
        end
      end
      // ---- rising edge
      clk = 1;
      #2;
      imem_rdata = next_insn;
      if (commit_valid === 1'bx || trap_valid === 1'bx) fail("X on commit_valid/trap_valid");
      if (!rst_n && (commit_valid || trap_valid)) fail("commit or trap during reset");
      if (rst_n) begin
        if (commit_valid && trap_valid) fail("commit and trap in the same cycle");
        if (commit_valid) begin
          if (^{commit_pc, commit_insn, commit_rd, commit_wdata, commit_mem_addr,
                commit_mem_wstrb, commit_mem_wdata} === 1'bx) fail("X in commit record");
          $fdisplay(fd, "C %0d %08x %08x %0d %08x %08x %x %08x", cycle, commit_pc, commit_insn,
                    commit_rd, commit_wdata, commit_mem_addr, commit_mem_wstrb, commit_mem_wdata);
          if (commit_mem_wstrb != 0) begin
            if (sq_head == sq_tail) fail("store committed without an accepted bus write");
            else begin
              if (commit_mem_addr !== sq_addr[sq_head[3:0]] ||
                  commit_mem_wstrb !== sq_strb[sq_head[3:0]])
                fail("store commit address/strobes differ from the bus write");
              for (lane = 0; lane < 4; lane = lane + 1)
                if (commit_mem_wstrb[lane] && commit_mem_wdata[8*lane +: 8] !==
                    sq_data[sq_head[3:0]][8*lane +: 8])
                  fail("store commit data differ from the bus write");
              sq_head = sq_head + 1;
            end
            if (commit_mem_addr == TOHOST && commit_mem_wdata != 0) host_committed = 1;
          end
        end
        if (trap_valid) begin
          if (^{trap_pc, trap_cause, trap_tval} === 1'bx) fail("X in trap record");
          $fdisplay(fd, "T %0d %08x %0d %08x", cycle, trap_pc, trap_cause, trap_tval);
        end
      end
      // ---- bookkeeping for the next cycle
      if (rsp_taken) begin
        $fdisplay(fd, "R %0d %08x %0d", cycle, dmem_rsp_rdata, dmem_rsp_err);
        pending = 0;
      end else if (pending && resp_cnt > 0) resp_cnt = resp_cnt - 1;
      if (accepted) begin
        pending = 1;
        req_seen = 0;
        if (resp_cfg > 0) resp_cnt = resp_cfg - 1;
        else begin r = next_rand(0); resp_cnt = (r[11:10] == 0) ? r[2:0] : r[0]; end
      end else if (req_seen && ready_cnt > 0) ready_cnt = ready_cnt - 1;
      clk = 0;
      #2;
      cycle = cycle + 1;
    end
  endtask

  task do_reset;
    begin
      $fdisplay(fd, "X %0d", cycle);
      if (reset_phase == 1) begin
        // assert in the middle of a high phase, away from any clock edge
        clk = 1; #1; rst_n = 0; #1;
        if (commit_valid !== 0 || trap_valid !== 0 || dmem_req_valid !== 0 ||
            dmem_rsp_ready !== 0 || imem_valid !== 0)
          fail("valid outputs not cleared asynchronously by reset");
        clk = 0; #2;
      end else begin
        rst_n = 0; #1;
        if (commit_valid !== 0 || trap_valid !== 0 || dmem_req_valid !== 0 ||
            dmem_rsp_ready !== 0 || imem_valid !== 0)
          fail("valid outputs not cleared asynchronously by reset");
        #1;
      end
      bus_clear;
      imem_rdata = 32'h0000_0013;
      if (reset_phase != 2) begin step; step; end   // phase 2: no clock edge during reset
      if (imem_addr !== BASE) fail("fetch address is not the reset PC during reset");
      rst_n = 1;
    end
  endtask

  initial begin
    if (!$value$plusargs("IMAGE=%s", image_file)) begin
      $display("TB_ERROR IMAGE plusarg required"); $finish;
    end
    if (!$value$plusargs("TRACE=%s", trace_file)) begin
      $display("TB_ERROR TRACE plusarg required"); $finish;
    end
    have_memout = $value$plusargs("MEMOUT=%s", memout_file);
    max_cycles = 200000; seed = 1; resp_cfg = 1; ready_cfg = 0;
    reset_at = -1; reset_phase = 0; ftrace = 0;
    if ($value$plusargs("MAX_CYCLES=%d", max_cycles)) begin end
    if ($value$plusargs("SEED=%d", seed)) begin end
    if ($value$plusargs("RESP=%d", resp_cfg)) begin end
    if ($value$plusargs("READY=%d", ready_cfg)) begin end
    if ($value$plusargs("RESET_AT=%d", reset_at)) begin end
    if ($value$plusargs("RESET_PHASE=%d", reset_phase)) begin end
    if ($value$plusargs("FTRACE=%d", ftrace)) begin end
    fd = $fopen(trace_file, "w");
    rng = seed ^ 32'h9e37_79b9;
    if (rng == 0) rng = 32'h1234_5678;
    errors = 0; cycle = 0;
    clk = 0; rst_n = 0;
    imem_rdata = 32'h0000_0013;
    dmem_req_ready = 0; dmem_rsp_valid = 0; dmem_rsp_rdata = 0; dmem_rsp_err = 0;
    bus_clear;
    #1;
    if (commit_valid !== 0 || trap_valid !== 0 || dmem_req_valid !== 0 ||
        dmem_rsp_ready !== 0)
      fail("valid outputs not cleared by reset before any clock");
    #1;
    step; step;
    if (imem_addr !== BASE) fail("fetch address is not the reset PC during reset");
    rst_n = 1;
    while (cycle < max_cycles && !(host_written && host_committed) && errors == 0) begin
      step;
      if (cycle == reset_at) do_reset;
    end
    if (errors == 0 && !(host_written && host_committed))
      $fdisplay(fd, "E %0d timeout", cycle);
    else if (errors == 0) begin
      if (pending || dmem_req_valid) fail("transaction outstanding at completion");
      if (sq_head != sq_tail) fail("accepted stores remain uncommitted");
    end
    $fdisplay(fd, "D %0d %08x %0d", cycle, host_value, errors);
    $fclose(fd);
    if (have_memout) $writememh(memout_file, mem);
    $finish;
  end
endmodule
