module multicast_switch (
    input  logic             clk, rst_n,
    input  logic [3:0]       in_valid,
    output logic [3:0]       in_ready,
    input  logic [3:0][31:0] in_data,
    input  logic [3:0]       in_last,
    input  logic [3:0][3:0]  in_dest,
    output logic [3:0]       out_valid,
    input  logic [3:0]       out_ready,
    output logic [3:0][31:0] out_data,
    output logic [3:0]       out_last,
    output logic [3:0][1:0]  out_source
);
    logic [7:0] full_q;
    logic [3:0] pending_q [0:7];
    logic [31:0] packet_q [0:7][0:3];
    logic [1:0] last_q [0:7];
    logic [3:0] head_q, tail_q;
    logic [1:0] rx_word_q [0:3];

    logic [3:0] active_q;
    logic [2:0] owner_q [0:3];
    logic [1:0] tx_word_q [0:3], round_q [0:3];
    logic [3:0] grant_valid;
    logic [2:0] grant_slot [0:3];

    logic [3:0] retired [0:7];
    for (genvar g=0;g<8;g++) begin
        for (genvar p=0;p<4;p++)
            assign retired[g][p] = active_q[p] && owner_q[p]==3'(g) && out_ready[p] && out_last[p];
    end
    always_comb begin
        for (int src = 0; src < 4; ++src)
            in_ready[src] = rst_n && (rx_word_q[src] != 0 || !full_q[{2'(src), tail_q[src]}]);
        for (int dst = 0; dst < 4; ++dst) begin
            logic [3:0] available, chosen;
            out_valid[dst] = rst_n && active_q[dst];
            out_data[dst] = '0;
            for (int slot=0; slot<8; ++slot)
                for (int k=0; k<4; ++k)
                    out_data[dst] |= packet_q[slot][k] &
                        {32{owner_q[dst]==3'(slot) && tx_word_q[dst]==2'(k)}};
            out_last[dst] = tx_word_q[dst] == last_q[owner_q[dst]];
            out_source[dst] = owner_q[dst][2:1];
            grant_valid[dst] = 1'b0;
            grant_slot[dst] = '0;
            for (int src = 0; src < 4; ++src) begin
                logic even_ready, odd_ready;
                even_ready = full_q[2*src] && pending_q[2*src][dst] &&
                             !(active_q[dst] && owner_q[dst] == 3'(2*src));
                odd_ready = full_q[2*src+1] && pending_q[2*src+1][dst] &&
                            !(active_q[dst] && owner_q[dst] == 3'(2*src+1));
                available[src] = even_ready || odd_ready;
                chosen[src] = odd_ready && (!even_ready || head_q[src]);
            end
            begin
                logic [3:0] rotated, grant;
                rotated = available & (4'b1111 << round_q[dst]);
                if (rotated==0) rotated=available;
                grant = rotated & (~rotated+4'd1);
                grant_valid[dst] = |available;
                grant_slot[dst] = {|grant[3:2],grant[3]|grant[1],|(grant & chosen)};
            end
        end
    end

    // Payload need not be reset because only complete, occupied slots are visible.
    for (genvar s=0;s<8;s++) begin : store
        always_ff @(posedge clk)
            if (in_ready[s/2] && in_valid[s/2] && tail_q[s/2]==1'(s%2))
                packet_q[s][rx_word_q[s/2]] <= in_data[s/2];
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            full_q <= '0;
            head_q <= '0;
            tail_q <= '0;
            active_q <= '0;
            for (int slot = 0; slot < 8; ++slot) begin

                last_q[slot] <= '0;
            end
            for (int port = 0; port < 4; ++port) begin
                rx_word_q[port] <= '0;
                tx_word_q[port] <= '0;
                owner_q[port] <= '0;
                round_q[port] <= '0;
            end
        end else begin
            for (int src = 0; src < 4; ++src) begin
                logic [2:0] intake, oldest;
                intake = {2'(src), tail_q[src]};
                oldest = {2'(src), head_q[src]};
                if (full_q[oldest] && (pending_q[oldest] & ~retired[oldest]) == 0) begin
                    full_q[oldest] <= 1'b0;
                    head_q[src] <= ~head_q[src];
                end
                if (in_valid[src] && in_ready[src]) begin
                    if (in_last[src]) begin
                        last_q[intake] <= rx_word_q[src];
                        full_q[intake] <= 1'b1;
                        rx_word_q[src] <= '0;
                        tail_q[src] <= ~tail_q[src];
                    end else begin
                        rx_word_q[src] <= rx_word_q[src] + 2'd1;
                    end
                end
            end
            for (int dst = 0; dst < 4; ++dst) begin
                if (!active_q[dst] || (out_ready[dst] && out_last[dst])) begin
                    active_q[dst] <= grant_valid[dst];
                    if (grant_valid[dst]) begin
                        owner_q[dst] <= grant_slot[dst];
                        round_q[dst] <= grant_slot[dst][2:1] + 2'd1;
                        tx_word_q[dst] <= '0;
                    end
                end else if (out_ready[dst]) begin
                    tx_word_q[dst] <= tx_word_q[dst] + 2'd1;
                end
            end
        end
    end
    // Pending destinations are sampled once per packet. A slot accepting
    // a new header can never also be transmitting its last word.
    for (genvar s=0;s<8;s++) begin : destinations
        wire header = in_ready[s/2] && in_valid[s/2] &&
                      tail_q[s/2] == 1'(s%2) && rx_word_q[s/2]==0;
        always_ff @(posedge clk) begin
            for (int d=0;d<4;d++) begin
                if (header) pending_q[s][d] <= in_dest[s/2][d];
                else if (active_q[d] && owner_q[d]==3'(s) && out_ready[d] && out_last[d])
                    pending_q[s][d] <= 0;
            end
        end
    end
endmodule
