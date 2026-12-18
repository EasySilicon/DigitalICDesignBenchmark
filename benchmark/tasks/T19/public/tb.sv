`timescale 1ns/1ps
module tb_T19;
  logic clk, rst_n, tick;
  logic s_valid;
  logic s_ready;
  logic [1:0] s_id;
  logic [3:0] s_tag;
  logic s_open;
  logic [7:0] s_seq;
  logic [31:0] s_data;
  logic [3:0] s_keep;
  logic s_end;
  logic m_valid;
  logic m_ready;
  logic [1:0] m_id;
  logic [3:0] m_tag;
  logic [1:0] m_status;
  logic [15:0] m_data;
  logic [1:0] m_keep;
  logic m_last;
  logic [7:0] m_crc;
  packet_reassembly dut(.*);
  always #5 clk=~clk;
  initial #100000 $fatal(1,"timeout");
  initial begin
    clk='0;
    rst_n='0;
    tick='0;
    s_valid='0;
    s_id='0;
    s_tag='0;
    s_open='0;
    s_seq='0;
    s_data='0;
    s_keep='0;
    s_end='0;
    m_ready='0;
    repeat (3) @(negedge clk);
    if ({s_ready,m_valid} !== '0) $fatal(1,"reset");
    rst_n=1;
    s_open=1; s_id=1; s_tag=2;
    s_valid=1;
    do @(posedge clk); while (s_ready!==1'b1);
    @(negedge clk); s_valid=0;
    s_open=0; s_end=1; s_keep=1; s_data=1;
    s_valid=1;
    do @(posedge clk); while (s_ready!==1'b1);
    @(negedge clk); s_valid=0;
    m_ready=1;
    do @(posedge clk); while (m_valid!==1'b1);
    if (m_status!=0 || m_id!=1 || m_tag!=2 || !m_last ||
        m_keep!=1 || m_data!=1 || m_crc!=7) $fatal(1,"single byte");
    $display("PASS T19");
    $finish;
  end
endmodule
