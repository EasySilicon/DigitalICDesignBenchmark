// Private contract slice: 单行对齐 16 字节搬运，任意 128 位读回数据，读写 ID、有效拍掩码、写阻塞和完成
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic         rst_n;
    logic         cmd_valid;
    logic         cmd_ready;
    logic         cmd_queue;
    logic [7:0]   cmd_tag;
    logic [31:0]  cmd_src, cmd_dst;
    logic [7:0]   cmd_src_stride, cmd_dst_stride;
    logic [3:0]   cmd_rows;
    logic [7:0]   cmd_row_bytes;
    logic         rd_valid;
    logic         rd_ready;
    logic [1:0]   rd_id, rd_len_m1;
    logic [31:0]  rd_addr;
    logic         rr_valid;
    logic         rr_ready;
    logic [1:0]   rr_id;
    logic [127:0] rr_data;
    logic         rr_last, rr_error;
    logic         wr_valid;
    logic         wr_ready;
    logic [1:0]   wr_id, wr_len_m1;
    logic [31:0]  wr_addr;
    logic [511:0] wr_data;
    logic [63:0]  wr_strb;
    logic         wb_valid;
    logic         wb_ready;
    logic [1:0]   wb_id;
    logic         wb_error;
    logic         done_valid;
    logic         done_ready;
    logic         done_queue;
    logic [7:0]   done_tag;
    logic [1:0]   done_status;
    logic [2:0]   done_fail_row;
    logic [10:0]  done_bytes;
    dma_2d dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({cmd_ready,rd_valid,rr_ready,wr_valid,wb_ready,done_valid} == '0);

    logic c=0,r=0,a=0,w=0,b=0,d=0,rs=0,ws=0,ds=0,blocked=0;
    logic [1:0] ri,wi;
    logic [511:0] saved;
    logic [7:0] tag;
    always_ff @(posedge clk) if(!rst_n) tag<=ready;
    assign cmd_valid=rst_n&&!c; assign cmd_queue=0; assign cmd_tag=tag;
    assign cmd_src='h1000; assign cmd_dst='h2000; assign cmd_rows=1;
    assign cmd_src_stride=16; assign cmd_dst_stride=16; assign cmd_row_bytes=16;
    assign rd_ready=1; assign wr_ready=blocked; assign done_ready=ready[2];
    assign rr_valid=r&&!a; assign rr_id=ri; assign rr_data=x;
    assign rr_last=1; assign rr_error=0;
    assign wb_valid=w&&!b; assign wb_id=wi; assign wb_error=0;
    always_ff @(posedge clk) if(rst_n) begin
        if(cmd_valid&&cmd_ready) c<=1;
        if(rd_valid) ri<=rd_id;
        if(rd_valid&&rd_ready) r<=1;
        if(rr_valid&&rr_ready) a<=1;
        if(wr_valid) begin wi<=wr_id; saved<=wr_data; end
        if(wr_valid&&wr_ready) w<=1;
        if(wb_valid&&wb_ready) b<=1;
        if(done_valid&&done_ready) d<=1;
        rs<=rd_valid&&!rd_ready; ws<=wr_valid&&!wr_ready; ds<=done_valid&&!done_ready;
        if(wr_valid&&!wr_ready) blocked<=1;
    end
    always_comb if(rst_n) begin
        if(rs) assert(rd_valid&&rd_id==ri);
        if(ws) assert(wr_valid&&wr_id==wi&&saved==wr_data);
        if(ds) assert(done_valid);
        if(rd_valid) assert(!r && (c||(cmd_valid&&cmd_ready)) && rd_addr=='h1000 && rd_len_m1==0);
        if(wr_valid) assert(!w && (a||(rr_valid&&rr_ready)) && wr_addr=='h2000 &&
                          wr_len_m1==0 && wr_strb[15:0]=='1 && wr_data[127:0]==x);
        if(done_valid) assert(!d && (b||(wb_valid&&wb_ready)) && done_queue==0 &&
                           done_tag==tag && done_status==0 && done_bytes==16 && done_fail_row==0);
        cover(blocked&&done_valid&&done_ready);
    end

endmodule
