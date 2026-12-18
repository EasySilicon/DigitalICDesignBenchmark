`timescale 1ns/1ps
module tb_T13;
  logic clk, rst_n;
  logic [3:0] in_valid;
  logic [3:0] in_ready;
  logic [3:0][31:0] in_data;
  logic [3:0] in_last;
  logic [3:0][3:0] in_dest;
  logic [3:0] out_valid;
  logic [3:0] out_ready;
  logic [3:0][31:0] out_data;
  logic [3:0] out_last;
  logic [3:0][1:0] out_source;
  multicast_switch dut(.*);
  always #5 clk=~clk;
  initial #100000 $fatal(1,"timeout");
  initial begin
    clk='0;
    rst_n='0;
    in_valid='0;
    in_data='0;
    in_last='0;
    in_dest='0;
    out_ready='0;
    repeat (3) @(negedge clk);
    if ({in_ready,out_valid} !== '0) $fatal(1,"reset");
    rst_n=1;
    in_dest[1]=4; in_last[1]=1; in_data[1]=32'ha5; in_valid[1]=1;
    do @(posedge clk); while (in_ready[1]!==1'b1);
    @(negedge clk); in_valid=0; out_ready='1;
    do @(posedge clk); while (out_valid[2]!==1'b1);
    if (out_valid!=4 || out_source[2]!=1 || !out_last[2] || out_data[2]!=32'ha5) $fatal(1,"route");
    $display("PASS T13");
    $finish;
  end
endmodule
