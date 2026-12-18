module transactional_store (
    input logic clk, rst_n,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [2:0] cmd_op,
    input logic [7:0] cmd_tag,
    input logic [3:0] cmd_dst, cmd_src, cmd_arg,
    input logic [7:0] cmd_data, cmd_mask, cmd_expect,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic [7:0] rsp_tag, rsp_data,
    output logic [2:0] rsp_status,
    output logic [1:0] rsp_depth,
    output logic [15:0] rsp_dirty
);
endmodule
