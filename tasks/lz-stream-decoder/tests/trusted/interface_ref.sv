module lz_stream_decoder (
    input  logic        clk, rst_n,
    input  logic        s_valid,
    output logic        s_ready,
    input  logic [7:0]  s_data,
    input  logic        s_last,
    output logic        m_valid,
    input  logic        m_ready,
    output logic [7:0]  m_data,
    output logic        done_valid,
    input  logic        done_ready,
    output logic [1:0]  done_status,
    output logic [10:0] done_bytes
);
endmodule
