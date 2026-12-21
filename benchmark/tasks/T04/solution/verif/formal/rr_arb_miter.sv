// Miter: delivered RTL vs. reference formulation.  `diff` must never be 1.
// out_data / out_id are compared only while out_valid is high (they are
// don't-care otherwise, per the task statement).
module rr_arb_miter #(
  parameter int N     = 4,
  parameter int WIDTH = 8
) (
  input  logic                    clk,
  input  logic                    rst_n,
  input  logic [N-1:0]            in_valid,
  input  logic [N-1:0][WIDTH-1:0] in_data,
  input  logic                    out_ready,
  output logic                    diff
);
  logic [N-1:0]         a_rdy, b_rdy;
  logic                 a_v, b_v;
  logic [WIDTH-1:0]     a_d, b_d;
  logic [$clog2(N)-1:0] a_id, b_id;

  round_robin_stream_arbiter #(.N(N), .WIDTH(WIDTH)) dut (
    .clk, .rst_n, .in_valid, .in_ready(a_rdy), .in_data,
    .out_valid(a_v), .out_ready, .out_data(a_d), .out_id(a_id));
  rr_arb_ref #(.N(N), .WIDTH(WIDTH)) gold (
    .clk, .rst_n, .in_valid, .in_ready(b_rdy), .in_data,
    .out_valid(b_v), .out_ready, .out_data(b_d), .out_id(b_id));

  assign diff = (a_v != b_v) || (a_rdy != b_rdy) ||
                (a_v && ((a_d != b_d) || (a_id != b_id)));
endmodule
