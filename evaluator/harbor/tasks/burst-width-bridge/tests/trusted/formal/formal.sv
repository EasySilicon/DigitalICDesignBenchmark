// Private contract slice: 高半字单字写，任意数据和标签，成功或错误响应，检查对齐、掩码和完成
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic         rst_n;
    logic         cmd_valid;
    logic         cmd_ready;
    logic [1:0]   cmd_tag;
    logic         cmd_write;
    logic [31:0]  cmd_addr;
    logic [1:0]   cmd_words_m1;
    logic [127:0] cmd_data;
    logic [15:0]  cmd_strb;
    logic         req_valid;
    logic         req_ready;
    logic [1:0]   req_tag, req_index;
    logic         req_write;
    logic [31:0]  req_addr;
    logic [63:0]  req_data;
    logic [7:0]   req_strb;
    logic         rsp_valid;
    logic         rsp_ready;
    logic [1:0]   rsp_tag, rsp_index;
    logic [63:0]  rsp_data;
    logic         rsp_error;
    logic         done_valid;
    logic         done_ready;
    logic [1:0]   done_tag;
    logic [127:0] done_data;
    logic         done_error;
    burst_width_bridge dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({cmd_ready,req_valid,rsp_ready,done_valid} == '0);

    logic sent=0,req=0,rsp=0,got=0,rs=0,ds=0;
    logic [31:0] low;
    assign cmd_valid=rst_n&&!sent; assign cmd_write=1; assign cmd_tag=x[34:33];
    assign cmd_addr='h1004; assign cmd_words_m1=0; assign cmd_data={96'b0,x[31:0]}; assign cmd_strb=15;
    assign req_ready=ready[0]; assign rsp_valid=req&&!rsp; assign rsp_index=0;
    assign rsp_tag=cmd_tag; assign rsp_error=x[32]; assign rsp_data=0; assign done_ready=ready[1];
    always_ff @(posedge clk) if(rst_n) begin
        if(cmd_valid&&cmd_ready) sent<=1;
        if(req_valid&&req_ready) req<=1;
        if(rsp_valid&&rsp_ready) rsp<=1;
        if(done_valid&&done_ready) got<=1;
        rs<=req_valid&&!req_ready; ds<=done_valid&&!done_ready; low<=req_data[31:0];
    end
    always_comb if(rst_n) begin
        if(rs) assert(req_valid && req_data[31:0]==low);
        if(ds) assert(done_valid);
        if(req_valid) assert(!req && (sent||(cmd_valid&&cmd_ready)) && req_tag==cmd_tag &&
             req_index==0 && req_addr=='h1000 && req_write && req_strb=='hf0 && req_data[63:32]==x[31:0]);
        if(done_valid) assert(!got && (rsp||(rsp_valid&&rsp_ready)) &&
             done_error==rsp_error && done_tag==cmd_tag && done_data==0);
        cover(ds&&done_valid&&done_ready&&rsp_error);
    end

endmodule
