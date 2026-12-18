module ecc_scrub_store (
    input  logic        clk, rst_n,
    input  logic [1:0]  req_valid,
    output logic [1:0]  req_ready,
    input  logic [3:0]  req_op,
    input  logic [11:0] req_addr,
    input  logic [63:0] req_wdata,
    input  logic [77:0] req_flip,
    input  logic [15:0] req_tag,
    output logic [1:0]  rsp_valid,
    input  logic [1:0]  rsp_ready,
    output logic [3:0]  rsp_status,
    output logic [63:0] rsp_rdata,
    output logic [15:0] rsp_tag,
    input  logic        scrub_enable,
    output logic        scrub_step,
    output logic [5:0]  scrub_addr,
    output logic [1:0]  scrub_status
);
endmodule
