// Private contract slice: 不同 bank 并发注错和读零，低 32 个码位任意单比特注错后读纠正，响应和背压
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic        rst_n;
    logic [1:0]  req_valid;
    logic [1:0]  req_ready;
    logic [3:0]  req_op;
    logic [11:0] req_addr;
    logic [63:0] req_wdata;
    logic [77:0] req_flip;
    logic [15:0] req_tag;
    logic [1:0]  rsp_valid;
    logic [1:0]  rsp_ready;
    logic [3:0]  rsp_status;
    logic [63:0] rsp_rdata;
    logic [15:0] rsp_tag;
    logic        scrub_enable;
    logic        scrub_step;
    logic [5:0]  scrub_addr;
    logic [1:0]  scrub_status;
    ecc_scrub_store dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({req_ready,rsp_valid,scrub_step} == '0);

    logic [1:0] sent=0,got=0,stall=0;
    logic read_sent=0,read_got=0;
    logic [3:0] age=0,age1=0;
    assign req_valid={rst_n&&!sent[1],rst_n&&(!sent[0]||(got[0]&&!read_sent))};
    assign req_op=sent[0]?0:2; assign req_addr={6'd1,6'd0}; assign req_wdata=0;
    assign req_flip=78'b1<<x[4:0]; assign req_tag=x[15:0]; assign scrub_enable=0;
    assign rsp_ready=ready[1:0];
    always_ff @(posedge clk) if(rst_n) begin
        sent<=sent|(req_valid&req_ready); got<=got|(rsp_valid&rsp_ready);
        if(got[0]&&req_valid[0]&&req_ready[0]) read_sent<=1;
        if(got[0]&&rsp_valid[0]&&rsp_ready[0]) read_got<=1;
        stall<=rsp_valid&~rsp_ready;
        if(age1<10) age1<=age1+1;
        if(!sent[0] || (req_valid[0]&&req_ready[0])) age<=1;
        else if(age<10) age<=age+1;
    end
    always_comb if(rst_n) begin
        if(!sent[0]) assert(req_ready==3);
        if(req_valid[0]) assert(req_ready[0]);
        assert(!scrub_step && (stall&~rsp_valid)==0);
        if(age1>=5) assert(got[1]||rsp_valid[1]);
        if(age>=5) begin
            assert((got[0]&&!read_sent)||read_got||rsp_valid[0]);
        end
        if(rsp_valid[1]) assert(!got[1]&&(sent[1]||(req_valid[1]&&req_ready[1]))&&rsp_tag[15:8]==req_tag[15:8]&&
                               rsp_status[3:2]==0&&rsp_rdata[63:32]==0);
        if(rsp_valid[0]) assert(!read_got && ((req_valid[0]&&req_ready[0]) || (sent[0]&&(!got[0]||read_sent))) &&
                  rsp_status[1:0]==(got[0]?1:0) && rsp_tag[7:0]==req_tag[7:0] && rsp_rdata[31:0]==0);
        cover(got[1]&&got[0]&&stall[0]&&rsp_valid[0]&&rsp_ready[0]);
    end

endmodule
