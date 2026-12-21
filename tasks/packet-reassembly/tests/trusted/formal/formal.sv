// Private contract slice: 序号 255 回绕，任意双字节报文的 CRC-8、封包时序和背压
module sky_proof(input logic clk, input logic [127:0] seed, input logic [7:0] ready);
    logic rst_n, tick;
    logic s_valid;
    logic s_ready;
    logic [1:0] s_id;
    logic [3:0] s_tag;
    logic s_open;
    logic [7:0] s_seq;
    logic [31:0] s_data;
    logic [3:0] s_keep;
    logic s_end;
    logic m_valid;
    logic m_ready;
    logic [1:0] m_id;
    logic [3:0] m_tag;
    logic [1:0] m_status;
    logic [15:0] m_data;
    logic [1:0] m_keep;
    logic m_last;
    logic [7:0] m_crc;
    packet_reassembly dut(.*);
    // One sampled reset, then arbitrary data fixed for this transaction.
    logic released=0;
    logic [127:0] x;
    always_ff @(posedge clk) begin
        released<=1;
        if (!released) x<=seed;
    end
    assign rst_n=released;
    always_comb if (!rst_n) assert ({s_ready,m_valid} == '0);

    logic [1:0] phase=0;
    logic blocked=0;
    assign s_valid=rst_n&&phase<2; assign s_open=phase==0; assign s_seq=255;
    assign s_tag=x[19:16]; assign s_id=0; assign s_data={16'b0,x[15:0]};
    assign s_keep=3; assign s_end=phase==1; assign tick=0; assign m_ready=ready[0];
    function automatic [7:0] crc(input [15:0] data);
        logic [7:0] v;
        v=0;
        for(int i=0;i<2;i++) begin
            v^=data[i*8+:8];
            for(int k=0;k<8;k++) v=(v<<1)^(v[7]?8'h07:8'h00);
        end
        return v;
    endfunction
    always_ff @(posedge clk) if(rst_n) begin
        if((s_valid&&s_ready)||(m_valid&&m_ready)) phase<=phase+1;
        blocked<=m_valid&&!m_ready;
    end
    always_comb if(rst_n) begin
        assert(s_ready && m_valid==(phase==2));
        if(m_valid) assert(m_id==0 && m_tag==s_tag && m_status==0 && m_last &&
                         m_keep==3 && m_data==x[15:0] && m_crc==crc(x[15:0]));
        cover(blocked&&m_valid&&m_ready);
    end

endmodule
