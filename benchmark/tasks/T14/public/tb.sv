`timescale 1ns/1ps
module tb_T14;
  logic clk, rst_n;
  logic [1:0] req_valid;
  logic [1:0] req_ready;
  logic [3:0] req_op;
  logic [11:0] req_addr;
  logic [63:0] req_wdata;
  logic [77:0] req_flip;
  logic [15:0] req_tag;
  logic [1:0] rsp_valid;
  logic [1:0] rsp_ready;
  logic [3:0] rsp_status;
  logic [63:0] rsp_rdata;
  logic [15:0] rsp_tag;
  logic scrub_enable;
  logic scrub_step;
  logic [5:0] scrub_addr;
  logic [1:0] scrub_status;
  ecc_scrub_store dut(.*);
  always #5 clk=~clk;
  initial #100000 $fatal(1,"timeout");
  initial begin
    clk='0;
    rst_n='0;
    req_valid='0;
    req_op='0;
    req_addr='0;
    req_wdata='0;
    req_flip='0;
    req_tag='0;
    rsp_ready='0;
    scrub_enable='0;
    repeat (3) @(negedge clk);
    if ({req_ready,rsp_valid,scrub_step} !== '0) $fatal(1,"reset");
    rst_n=1;
    req_tag=25; req_addr=6; req_valid=1;
    do @(posedge clk); while (req_ready[0]!==1'b1);
    @(negedge clk); req_valid=0; rsp_ready=1;
    do @(posedge clk); while (rsp_valid[0]!==1'b1);
    if (rsp_tag[7:0]!=25 || rsp_status[1:0]!=0 || rsp_rdata[31:0]!=0) $fatal(1,"initial read");
    $display("PASS T14");
    $finish;
  end
endmodule
