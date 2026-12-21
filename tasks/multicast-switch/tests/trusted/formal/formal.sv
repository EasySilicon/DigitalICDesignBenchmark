// Private contract slice: 输入零单拍多播，任意包含出口零的目的集合，各出口独立背压，检查来源、数据和重复
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic             rst_n;
    logic [3:0]       in_valid;
    logic [3:0]       in_ready;
    logic [3:0][31:0] in_data;
    logic [3:0]       in_last;
    logic [3:0][3:0]  in_dest;
    logic [3:0]       out_valid;
    logic [3:0]       out_ready;
    logic [3:0][31:0] out_data;
    logic [3:0]       out_last;
    logic [3:0][1:0]  out_source;
    multicast_switch dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({in_ready,out_valid} == '0);

    logic sent=0,blocked=0;
    logic [3:0] got=0,stall=0;
    wire [3:0] mask={x[34:32],1'b1};
    assign in_valid={3'b0,rst_n&&!sent}; assign in_last=1;
    assign in_data={96'b0,x[31:0]}; assign in_dest={12'b0,mask};
    assign out_ready=ready[3:0];
    always_ff @(posedge clk) if(rst_n) begin
        if(in_valid[0]&&in_ready[0]) sent<=1;
        got<=got|(out_valid&out_ready);
        stall<=out_valid&~out_ready;
        if(|(out_valid&~out_ready)) blocked<=1;
    end
    always_comb if(rst_n) begin
        assert((stall&~out_valid)==0);
        assert((out_valid&(~mask|got))==0);
        for(int i=0;i<4;i++) if(out_valid[i])
            assert(sent && out_last[i] && out_source[i]==0 && out_data[i]==x[31:0]);
        cover(mask==15 && blocked && got==mask);
    end

endmodule
