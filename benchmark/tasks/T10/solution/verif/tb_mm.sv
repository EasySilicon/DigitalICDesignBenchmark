// Self-checking stream testbench for npu_systolic_matmul_16x16.
// Reads a stimulus script (+stim=), drives the DUT reactively and writes a
// cycle-accurate event log (+log=) that verif/check_log.py verifies against the
// independent exact model.  The bench itself checks the output hold rule under
// back-pressure and the asynchronous reset behaviour (E lines / nonzero exit).
//
// stimulus commands (one per line):
//   b <start> <id> <mode> <gap> <a_scale> <b_scale> <a_data> <b_data>
//   r <idle_cycles> <hold_cycles>      asynchronous reset
//   w <cycles>                         idle
//   o <kind> <p1> <p2>                 out_ready: 0 always, 1 periodic p1 on /
//                                      p2 off, 2 random (p1/256 ready), 3 low
`timescale 1ns/1ps
module tb_mm;
  logic clk = 0;
  always #5 clk = ~clk;
  logic rst_n = 0;
  logic in_valid = 0, in_ready, in_start = 0;
  logic [15:0] in_block_id = 0;
  logic [3:0] mode = 0;
  logic [255:0] a_scale = 0, b_scale = 0;
  logic [1023:0] a_data = 0, b_data = 0;
  logic [3:0] out_valid;
  logic out_ready = 1;
  logic [63:0] out_block_id;
  logic [15:0] out_row;
  logic [4095:0] out_data;

  npu_systolic_matmul_16x16 dut (.*);

  string stim_name, log_name;
  int fd, fo, errors = 0;
  int cycle = 0;
  int or_kind = 0, or_p1 = 1, or_p2 = 0, or_cnt = 0;
  int unsigned lfsr = 32'h1234_5678;

  // ---------------- out_ready generator ----------------
  always @(negedge clk) begin
    case (or_kind)
      0: out_ready = 1;
      1: begin
           out_ready = (or_cnt < or_p1);
           or_cnt = (or_cnt + 1 >= or_p1 + or_p2) ? 0 : or_cnt + 1;
         end
      2: begin
           lfsr = lfsr ^ (lfsr << 13); lfsr = lfsr ^ (lfsr >> 17); lfsr = lfsr ^ (lfsr << 5);
           out_ready = ((lfsr & 255) < or_p1);
         end
      default: out_ready = 0;
    endcase
  end

  // ---------------- monitor ----------------
  bit held = 0;
  logic [3:0] h_valid;
  logic [63:0] h_id;
  logic [15:0] h_row;
  logic [4095:0] h_data;

  always @(posedge clk) begin
    if (rst_n) begin
      cycle = cycle + 1;
      $fwrite(fo, "C %0d %0d %0d %0d %0d\n", cycle, in_valid, in_ready, out_valid, out_ready);
      if (in_valid && in_ready)
        $fwrite(fo, "I %0d %0d %0h %0h\n", cycle, in_start, in_block_id, mode);
      if (held) begin
        if (out_valid !== h_valid) begin
          errors++; $fwrite(fo, "E %0d valid mask changed under backpressure\n", cycle);
        end
        for (int s = 0; s < 4; s++)
          if (h_valid[s] && (out_block_id[16*s +: 16] !== h_id[16*s +: 16] ||
                             out_row[4*s +: 4] !== h_row[4*s +: 4] ||
                             out_data[1024*s +: 1024] !== h_data[1024*s +: 1024])) begin
            errors++; $fwrite(fo, "E %0d slot %0d changed under backpressure\n", cycle, s);
          end
      end
      held = (out_valid != 0) && !out_ready;
      h_valid = out_valid; h_id = out_block_id; h_row = out_row; h_data = out_data;
      if (out_ready)
        for (int s = 0; s < 4; s++)
          if (out_valid[s])
            $fwrite(fo, "O %0d %0d %0h %0d %0h\n", cycle, s, out_block_id[16*s +: 16],
                    out_row[4*s +: 4], out_data[1024*s +: 1024]);
      if ($isunknown(out_valid) || $isunknown(in_ready)) begin
        errors++; $fwrite(fo, "E %0d X on control outputs\n", cycle);
      end
    end else begin
      held = 0;
    end
  end

  // ---------------- driver ----------------
  string cmd;
  int st, gap, n1, n2, n3, code;
  logic [15:0] id_v;
  logic [3:0] md_v;
  logic [255:0] as_v, bs_v;
  logic [1023:0] ad_v, bd_v;

  initial begin
    if (!$value$plusargs("stim=%s", stim_name)) $fatal(1, "missing +stim");
    if (!$value$plusargs("log=%s", log_name)) $fatal(1, "missing +log");
    fd = $fopen(stim_name, "r");
    fo = $fopen(log_name, "w");
    if (fd == 0 || fo == 0) $fatal(1, "cannot open files");
    repeat (3) @(negedge clk);
    rst_n = 1;
    @(negedge clk);
    while ($fscanf(fd, "%s", cmd) == 1) begin
      if (cmd == "b") begin
        code = $fscanf(fd, "%d %h %h %d %h %h %h %h", st, id_v, md_v, gap, as_v, bs_v, ad_v, bd_v);
        if (code != 8) $fatal(1, "bad b record");
        in_valid = 0;
        repeat (gap) @(negedge clk);
        in_valid = 1; in_start = st[0]; in_block_id = id_v; mode = md_v;
        a_scale = as_v; b_scale = bs_v; a_data = ad_v; b_data = bd_v;
        #1;
        while (!in_ready) begin @(negedge clk); #1; end
        @(negedge clk);
        in_valid = 0;
      end else if (cmd == "r") begin
        code = $fscanf(fd, "%d %d", n1, n2);
        in_valid = 0;
        repeat (n1) @(negedge clk);
        #2 rst_n = 0;
        $fwrite(fo, "R %0d\n", cycle);
        #1;
        if (out_valid !== 4'b0) begin
          errors++; $fwrite(fo, "E %0d out_valid not cleared by async reset\n", cycle);
        end
        repeat (n2) @(negedge clk);
        #3 rst_n = 1;
        @(negedge clk);
      end else if (cmd == "w") begin
        code = $fscanf(fd, "%d", n1);
        in_valid = 0;
        repeat (n1) @(negedge clk);
      end else if (cmd == "o") begin
        code = $fscanf(fd, "%d %d %d", n1, n2, n3);
        or_kind = n1; or_p1 = n2; or_p2 = n3; or_cnt = 0;
      end else begin
        $fatal(1, "unknown command %s", cmd);
      end
    end
    in_valid = 0;
    or_kind = 0;
    repeat (400) @(negedge clk);
    $fwrite(fo, "END %0d %0d\n", cycle, errors);
    $fclose(fo);
    if (errors != 0) begin
      $display("TB_FAIL errors=%0d", errors);
      $fatal(1, "testbench errors");
    end
    $display("TB_DONE cycles=%0d", cycle);
    $finish;
  end
endmodule
