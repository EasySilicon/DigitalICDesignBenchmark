module rate_fir (
    input  logic        clk, rst_n,
    input  logic        cfg_valid,
    output logic        cfg_ready,
    input  logic [1:0]  cfg_op,
    input  logic [2:0]  cfg_index,
    input  logic signed [11:0] cfg_value,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic signed [11:0] in_sample,
    output logic        out_valid,
    input  logic        out_ready,
    output logic signed [15:0] out_sample
);
endmodule
