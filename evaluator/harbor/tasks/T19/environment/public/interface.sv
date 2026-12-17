module packet_reassembly (
    input logic clk, rst_n, tick,
    input logic s_valid,
    output logic s_ready,
    input logic [1:0] s_id,
    input logic [3:0] s_tag,
    input logic s_open,
    input logic [7:0] s_seq,
    input logic [31:0] s_data,
    input logic [3:0] s_keep,
    input logic s_end,
    output logic m_valid,
    input logic m_ready,
    output logic [1:0] m_id,
    output logic [3:0] m_tag,
    output logic [1:0] m_status,
    output logic [15:0] m_data,
    output logic [1:0] m_keep,
    output logic m_last,
    output logic [7:0] m_crc
);
endmodule
