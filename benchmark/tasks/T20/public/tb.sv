`timescale 1ns/1ps
module tb_T20;
  logic clk, rst_n;
  logic cmd_valid;
  logic cmd_ready;
  logic [2:0] cmd_op;
  logic [7:0] cmd_tag;
  logic [3:0] cmd_dst, cmd_src, cmd_arg;
  logic [7:0] cmd_data, cmd_mask, cmd_expect;
  logic rsp_valid;
  logic rsp_ready;
  logic [7:0] rsp_tag, rsp_data;
  logic [2:0] rsp_status;
  logic [1:0] rsp_depth;
  logic [15:0] rsp_dirty;
  transactional_store dut(.*);
  always #5 clk=~clk;
  initial #100000 $fatal(1,"timeout");
  initial begin
    clk='0;
    rst_n='0;
    cmd_valid='0;
    cmd_op='0;
    cmd_tag='0;
    cmd_dst='0;
    cmd_src='0;
    cmd_arg='0;
    cmd_data='0;
    cmd_mask='0;
    cmd_expect='0;
    rsp_ready='0;
    repeat (3) @(negedge clk);
    if ({cmd_ready,rsp_valid} !== '0) $fatal(1,"reset");
    rst_n=1;
    cmd_op=4; cmd_tag=7;
    cmd_valid=1;
    do @(posedge clk); while (cmd_ready!==1'b1);
    @(negedge clk); cmd_valid=0;
    rsp_ready=1;
    do @(posedge clk); while (rsp_valid!==1'b1);
    if (rsp_tag!=7 || rsp_status!=0 || rsp_depth!=1 || rsp_dirty!=0) $fatal(1,"begin");
    $display("PASS T20");
    $finish;
  end
endmodule
