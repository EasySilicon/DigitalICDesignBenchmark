// Private contract slice: 单行同列有符号负三倍乘积、独立接收和结果背压
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic        rst_n;
    logic        job_valid;
    logic        job_ready;
    logic [4:0]  job_rows;
    logic [5:0]  job_b_count;
    logic [6:0]  job_a0_count, job_a1_count;
    logic        b_valid;
    logic        b_ready;
    logic [3:0]  b_col;
    logic signed [7:0] b_value;
    logic        a0_valid;
    logic        a0_ready;
    logic [3:0]  a0_row, a0_col;
    logic signed [7:0] a0_value;
    logic        a1_valid;
    logic        a1_ready;
    logic [3:0]  a1_row, a1_col;
    logic signed [7:0] a1_value;
    logic        out_valid;
    logic        out_ready;
    logic [3:0]  out_row;
    logic signed [15:0] out_value;
    logic        out_last;
    sparse_mac dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({job_ready,b_ready,a0_ready,a1_ready,out_valid} == '0);

    logic job=0,a=0,b=0,got=0,stall=0;
    assign job_valid=rst_n&&!job; assign job_rows=1; assign job_a0_count=1;
    assign job_a1_count=0; assign job_b_count=1;
    assign b_valid=job&&!b; assign a0_valid=job&&!a;
    assign a1_valid=0; assign a1_col=0; assign a1_row=0; assign a1_value=0;
    assign a0_row=0; assign a0_col=x[11:8]; assign b_col=a0_col;
    assign a0_value=-3; assign b_value=x[7:0]; assign out_ready=ready[0];
    wire signed [15:0] expected=-16'sd3 * $signed(b_value);
    always_ff @(posedge clk) if(rst_n) begin
        if(job_valid&&job_ready) job<=1;
        if(b_valid&&b_ready) b<=1;
        if(a0_valid&&a0_ready) a<=1;
        if(out_valid&&out_ready) got<=1;
        stall<=out_valid&&!out_ready;
    end
    always_comb if(rst_n) begin
        assert(!stall||out_valid);
        if(out_valid) assert(!got && (a||(a0_valid&&a0_ready)) && (b||(b_valid&&b_ready))
                            && out_last && out_row==0 && out_value==expected);
        cover(stall&&out_valid&&out_ready);
    end

endmodule
