// Private contract slice: 任意地址写、开启事务、覆盖、父层读、回滚、当前层读，核对写集合和响应时序
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic rst_n;
    logic cmd_valid;
    logic cmd_ready;
    logic [2:0] cmd_op;
    logic [7:0] cmd_tag;
    logic [3:0] cmd_dst, cmd_src, cmd_arg;
    logic [7:0] cmd_data, cmd_mask, cmd_expect;
    logic rsp_valid;
    logic rsp_ready;
    logic [7:0] rsp_tag, rsp_data;
    logic [2:0] rsp_status;
    logic [1:0] rsp_depth;
    logic [15:0] rsp_dirty;
    transactional_store dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({cmd_ready,rsp_valid} == '0);

    logic [2:0] i=0,last;
    logic pending=0,blocked=0;
    assign cmd_valid=rst_n&&i<6; assign cmd_tag={5'b0,i};
    assign cmd_op=(i==0||i==2)?1:i==1?4:i==4?6:0;
    assign cmd_arg=(i==3||i==4)?1:0; assign cmd_dst=x[19:16];
    assign cmd_src=0; assign cmd_mask='1; assign cmd_expect=0;
    assign cmd_data=(i==0)?x[7:0]:x[15:8]; assign rsp_ready=ready[0];
    always_ff @(posedge clk) if(rst_n) begin
        if(cmd_valid&&cmd_ready) begin last<=i; i<=i+1; pending<=1; end
        else if(rsp_ready) pending<=0;
        if(rsp_valid&&!rsp_ready) blocked<=1;
    end
    always_comb if(rst_n) begin
        assert(cmd_ready==(!rsp_valid||rsp_ready) && rsp_valid==pending);
        if(rsp_valid) begin
            assert(rsp_status==0 && rsp_tag=={5'b0,last});
            assert(rsp_depth==((last>=1&&last<=3)?1:0));
            assert(rsp_dirty==((last==2||last==3)?(16'b1<<cmd_dst):16'b0));
            assert(rsp_data==((last==2||last==3||last==5)?x[7:0]:8'b0));
        end
        cover(blocked&&rsp_valid&&rsp_ready&&last==5&&x[15:8]!=x[7:0]);
    end

endmodule
