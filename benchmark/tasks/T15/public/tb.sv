`timescale 1ns/1ps
module tb_T15;
  logic clk, rst_n;
  logic s_valid;
  logic s_ready;
  logic [7:0] s_data;
  logic s_last;
  logic m_valid;
  logic m_ready;
  logic [7:0] m_data;
  logic done_valid;
  logic done_ready;
  logic [1:0] done_status;
  logic [10:0] done_bytes;
  lz_stream_decoder dut(.*);
  always #5 clk=~clk;
  initial #100000 $fatal(1,"timeout");
  initial begin
    clk='0;
    rst_n='0;
    s_valid='0;
    s_data='0;
    s_last='0;
    m_ready='0;
    done_ready='0;
    repeat (3) @(negedge clk);
    if ({s_ready,m_valid,done_valid} !== '0) $fatal(1,"reset");
    rst_n=1;
    s_data=8'hc0; s_last=1;
    s_valid=1;
    do @(posedge clk); while (s_ready!==1'b1);
    @(negedge clk); s_valid=0;
    done_ready=1;
    do @(posedge clk); while (done_valid!==1'b1);
    if (m_valid || done_status!=0 || done_bytes!=0) $fatal(1,"empty frame");
    $display("PASS T15");
    $finish;
  end
endmodule
