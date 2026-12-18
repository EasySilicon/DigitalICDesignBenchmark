// Private contract slice: 默认配置下任意有符号首样本恒等输出、无重复、背压保持
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic        rst_n;
    logic        cfg_valid;
    logic        cfg_ready;
    logic [1:0]  cfg_op;
    logic [2:0]  cfg_index;
    logic signed [11:0] cfg_value;
    logic        in_valid;
    logic        in_ready;
    logic signed [11:0] in_sample;
    logic        out_valid;
    logic        out_ready;
    logic signed [15:0] out_sample;
    rate_fir dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({cfg_ready,in_ready,out_valid} == '0);

    assign cfg_valid=0; assign cfg_op=0; assign cfg_index=0; assign cfg_value=0;
    logic sent=0,got=0,stall=0;
    assign in_valid=rst_n && !sent; assign in_sample=x[11:0]; assign out_ready=ready[0];
    wire fire=in_valid && in_ready;
    always_ff @(posedge clk) if(rst_n) begin
        if (fire) sent<=1;
        if (out_valid && out_ready) got<=1;
        stall<=out_valid && !out_ready;
    end
    always_comb if(rst_n) begin
        assert (!stall || out_valid);
        if (out_valid) assert ((sent || fire) && !got && out_sample=={{4{x[11]}},x[11:0]});
        cover (stall && out_valid && out_ready);
    end

endmodule
