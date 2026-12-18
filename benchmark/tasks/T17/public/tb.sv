`timescale 1ns/1ps
module tb_T17;
  logic clk, rst_n;
  logic cfg_valid;
  logic cfg_ready;
  logic [1:0] cfg_op;
  logic [2:0] cfg_index;
  logic signed [11:0] cfg_value;
  logic in_valid;
  logic in_ready;
  logic signed [11:0] in_sample;
  logic out_valid;
  logic out_ready;
  logic signed [15:0] out_sample;
  rate_fir dut(.*);
  always #5 clk=~clk;
  initial #100000 $fatal(1,"timeout");
  initial begin
    clk='0;
    rst_n='0;
    cfg_valid='0;
    cfg_op='0;
    cfg_index='0;
    cfg_value='0;
    in_valid='0;
    in_sample='0;
    out_ready='0;
    repeat (3) @(negedge clk);
    if ({cfg_ready,in_ready,out_valid} !== '0) $fatal(1,"reset");
    rst_n=1;
    in_sample=12'sd37;
    in_valid=1;
    do @(posedge clk); while (in_ready!==1'b1);
    @(negedge clk); in_valid=0;
    out_ready=1;
    do @(posedge clk); while (out_valid!==1'b1);
    if (out_sample!=37) $fatal(1,"unity gain");
    $display("PASS T17");
    $finish;
  end
endmodule
