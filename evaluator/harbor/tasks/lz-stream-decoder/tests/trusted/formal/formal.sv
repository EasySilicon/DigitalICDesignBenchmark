// Private contract slice: 任意字面量加距离一的三字节重叠复制，检查输出、背压和完成计数
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic        rst_n;
    logic        s_valid;
    logic        s_ready;
    logic [7:0]  s_data;
    logic        s_last;
    logic        m_valid;
    logic        m_ready;
    logic [7:0]  m_data;
    logic        done_valid;
    logic        done_ready;
    logic [1:0]  done_status;
    logic [10:0] done_bytes;
    lz_stream_decoder dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({s_ready,m_valid,done_valid} == '0);

    localparam N=5, M=4;
    logic [3:0] i=0,n=0;
    logic ds=0,ms=0,got=0,blocked=0;
    assign s_valid=rst_n&&i<N; assign s_last=i==N-1;
    always_comb begin
        case(i)
            1:s_data=x[7:0]; 2:s_data=8'h40; 3:s_data=1; 4:s_data=8'hc0;
            default:s_data=0;
        endcase
    end
    assign m_ready=ready[0]; assign done_ready=ready[1];
    always_ff @(posedge clk) if(rst_n) begin
        if(s_valid&&s_ready) i<=i+1;
        if(m_valid&&m_ready) n<=n+1;
        if(done_valid&&done_ready) got<=1;
        ms<=m_valid&&!m_ready; ds<=done_valid&&!done_ready;
        if(m_valid&&!m_ready) blocked<=1;
    end
    always_comb if(rst_n) begin
        if(ms) assert(m_valid);
        if(ds) assert(done_valid);
        if(m_valid) assert(!got && n<M && m_data==x[7:0]);
        if(done_valid) assert(!got && (i==N||(i==N-1&&s_valid&&s_ready)) && (n==M||(n==M-1&&m_valid&&m_ready)) && done_status==0 && done_bytes==M);
        cover(blocked && done_valid && done_ready);
    end

endmodule
