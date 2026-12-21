module multicast_switch (
    input  logic             clk, rst_n,
    input  logic [3:0]       in_valid,
    output logic [3:0]       in_ready,
    input  logic [3:0][31:0] in_data,
    input  logic [3:0]       in_last,
    input  logic [3:0][3:0]  in_dest,
    output logic [3:0]       out_valid,
    input  logic [3:0]       out_ready,
    output logic [3:0][31:0] out_data,
    output logic [3:0]       out_last,
    output logic [3:0][1:0]  out_source
);
endmodule
