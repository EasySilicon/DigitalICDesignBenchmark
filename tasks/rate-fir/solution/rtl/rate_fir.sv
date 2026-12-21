module rate_fir (
    input  logic        clk, rst_n,
    input  logic        cfg_valid,
    output logic        cfg_ready,
    input  logic [1:0]  cfg_op,
    input  logic [2:0]  cfg_index,
    input  logic signed [11:0] cfg_value,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic signed [11:0] in_sample,
    output logic        out_valid,
    input  logic        out_ready,
    output logic signed [15:0] out_sample
);

    logic signed [11:0] shadow_coef [0:7];
    logic signed [11:0] active_coef [0:7];
    logic signed [11:0] history [0:7];
    logic [2:0] shadow_reload, active_reload, phase;
    logic commit_pending;
    logic cfg_fire, in_fire, advance, selected;

    logic [4:0] valid_pipe;
    logic signed [23:0] product [0:7];
    logic signed [25:0] group_sum [0:1];
    logic signed [26:0] full_sum;
    logic signed [15:0] result;

    assign cfg_ready = rst_n && !commit_pending;
    assign out_valid = rst_n && valid_pipe[4];
    assign out_sample = result;
    assign advance = rst_n && (!valid_pipe[4] || out_ready);
    assign in_ready = advance;
    assign cfg_fire = cfg_valid && cfg_ready;
    assign in_fire = in_valid && in_ready;
    assign selected = in_fire && (commit_pending || (phase == 3'd0));

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            commit_pending <= 1'b0;
            shadow_reload <= 3'd0;
            active_reload <= 3'd0;
            phase <= 3'd0;
            for (int i = 0; i < 8; i++) begin
                shadow_coef[i] <= (i == 0) ? 12'sd256 : 12'sd0;
                active_coef[i] <= (i == 0) ? 12'sd256 : 12'sd0;
                history[i] <= 12'sd0;
            end
        end else begin
            if (cfg_fire) begin
                case (cfg_op)
                    2'd0: shadow_coef[cfg_index] <= cfg_value;
                    // Store D-1 in three bits, including D=8.
                    2'd1: shadow_reload <= cfg_value[2:0] - 3'd1;
                    2'd2: commit_pending <= 1'b1;
                    default: begin end
                endcase
            end

            if (in_fire) begin
                history[0] <= in_sample;
                for (int i = 1; i < 8; i++) begin
                    history[i] <= history[i-1];
                end

                if (commit_pending) begin
                    // History and coefficients advance together for the MAC.
                    for (int i = 0; i < 8; i++) begin
                        active_coef[i] <= shadow_coef[i];
                    end
                    active_reload <= shadow_reload;
                    phase <= shadow_reload;
                    commit_pending <= 1'b0;
                end else if (phase == 3'd0) begin
                    phase <= active_reload;
                end else begin
                    phase <= phase - 3'd1;
                end
            end
        end
    end

    // Stalling the pipeline also holds the history used by its first stage.
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            valid_pipe <= 5'b0;
        end else if (advance) begin
            valid_pipe <= {valid_pipe[3:0], selected};
        end
    end

    // Reduce four signed products with two carry-save levels and one adder.
    // A signed 26-bit result covers the exact range of four products.
    function automatic logic signed [25:0] sum_four (
        input logic signed [23:0] p0, p1, p2, p3
    );
        logic [25:0] a, b, c, d;
        logic [25:0] s0, carry0, s1, carry1;
        begin
            a = {{2{p0[23]}}, p0};
            b = {{2{p1[23]}}, p1};
            c = {{2{p2[23]}}, p2};
            d = {{2{p3[23]}}, p3};
            s0 = a ^ b ^ c;
            carry0 = ((a & b) | ((a | b) & c)) << 1;
            s1 = s0 ^ carry0 ^ d;
            carry1 = ((s0 & carry0) | ((s0 | carry0) & d)) << 1;
            sum_four = s1 + carry1;
        end
    endfunction

    function automatic logic signed [15:0] quantize (
        input logic signed [26:0] acc
    );
        logic increment;
        logic [15:0] floor_low;
        begin
            // The upper bits give floor(acc/256), including for negative acc.
            // At a tie, increment exactly when that integer is odd.
            increment = acc[7] && ((|acc[6:0]) || acc[8]);
            floor_low = acc[23:8];

            if (acc[26] && !(&acc[25:23])) begin
                quantize = 16'sh8000;
            end else if (!acc[26] &&
                         ((|acc[25:23]) || (increment && (&acc[22:8])))) begin
                quantize = 16'sh7fff;
            end else begin
                quantize = floor_low + {15'b0, increment};
            end
        end
    endfunction

    always_ff @(posedge clk) begin
        if (advance && valid_pipe[0]) begin
            for (int i = 0; i < 8; i++) begin
                product[i] <= history[i] * active_coef[i];
            end
        end
        if (advance && valid_pipe[1]) begin
            group_sum[0] <= sum_four(product[0], product[1], product[2], product[3]);
            group_sum[1] <= sum_four(product[4], product[5], product[6], product[7]);
        end
        if (advance && valid_pipe[2]) begin
            full_sum <= $signed({group_sum[0][25], group_sum[0]})
                      + $signed({group_sum[1][25], group_sum[1]});
        end
        if (advance && valid_pipe[3]) begin
            result <= quantize(full_sum);
        end
    end

endmodule
