module sparse_mac (
    input  logic        clk, rst_n,
    input  logic        job_valid,
    output logic        job_ready,
    input  logic [4:0]  job_rows,
    input  logic [5:0]  job_b_count,
    input  logic [6:0]  job_a0_count, job_a1_count,
    input  logic        b_valid,
    output logic        b_ready,
    input  logic [3:0]  b_col,
    input  logic signed [7:0] b_value,
    input  logic        a0_valid,
    output logic        a0_ready,
    input  logic [3:0]  a0_row, a0_col,
    input  logic signed [7:0] a0_value,
    input  logic        a1_valid,
    output logic        a1_ready,
    input  logic [3:0]  a1_row, a1_col,
    input  logic signed [7:0] a1_value,
    output logic        out_valid,
    input  logic        out_ready,
    output logic [3:0]  out_row,
    output logic signed [15:0] out_value,
    output logic        out_last
);
    logic active, emitting;
    logic [3:0] last_row, output_row;
    logic [4:0] job_last_row;
    logic [5:0] b_left;
    logic [6:0] a_left [0:1];
    logic start_job, collecting, take_b, dispatch;

    logic [1:0] input_valid, input_ready, take_a;
    logic [6:0] input_count [0:1];
    logic [3:0] input_row [0:1];
    logic [3:0] input_col [0:1];
    logic signed [7:0] input_value [0:1];
    logic [1:0] pending, issue;
    logic [3:0] pending_row [0:1];
    logic [3:0] pending_col [0:1];
    logic signed [7:0] pending_value [0:1];
    logic collision, prefer_one;

    logic [15:0] b_written;
    logic signed [12:0] b_table [0:15];
    logic signed [12:0] b_read [0:1];
    logic [1:0] lookup_valid, product_valid;
    logic signed [27:0] row_read [0:1];
    logic signed [27:0] output_sum;

    assign job_ready = rst_n && !active;
    assign start_job = job_ready && job_valid;
    assign job_last_row = job_rows - 5'd1;
    assign collecting = active && !emitting;
    assign b_ready = rst_n && collecting && (b_left != 6'd0);
    assign take_b = b_ready && b_valid;
    assign dispatch = collecting && (b_left == 6'd0);

    assign input_valid = {a1_valid, a0_valid};
    assign {a1_ready, a0_ready} = input_ready;
    assign input_count[0] = job_a0_count;
    assign input_count[1] = job_a1_count;
    assign input_row[0] = a0_row;
    assign input_row[1] = a1_row;
    assign input_col[0] = a0_col;
    assign input_col[1] = a1_col;
    assign input_value[0] = a0_value;
    assign input_value[1] = a1_value;

    assign collision = (&pending) && (pending_row[0][0] == pending_row[1][0]);
    assign issue[0] = dispatch && pending[0] && (!collision || !prefer_one);
    assign issue[1] = dispatch && pending[1] && (!collision ||  prefer_one);

    assign out_valid = rst_n && emitting;
    assign out_row = output_row;
    assign out_last = out_valid && (output_row == last_row);
    assign output_sum = output_row[0] ? row_read[1] : row_read[0];
    assign out_value = ((&output_sum[27:15]) || !(|output_sum[27:15]))
                     ? output_sum[15:0]
                     : (output_sum[27] ? 16'h8000 : 16'h7fff);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            active <= 1'b0;
            emitting <= 1'b0;
            last_row <= 4'd0;
            output_row <= 4'd0;
            b_left <= 6'd0;
            prefer_one <= 1'b0;
        end else if (start_job) begin
            active <= 1'b1;
            last_row <= job_last_row[3:0];
            output_row <= 4'd0;
            b_left <= job_b_count;
            prefer_one <= 1'b0;
        end else if (collecting) begin
            if (take_b)
                b_left <= b_left - 6'd1;
            if (dispatch && collision)
                prefer_one <= !prefer_one;
            // Any products already in the final stage commit on this edge.
            if (dispatch && (a_left[0] == 7'd0) && (a_left[1] == 7'd0)
                         && !(|pending) && !(|lookup_valid))
                emitting <= 1'b1;
        end else if (out_valid && out_ready) begin
            if (out_last) begin
                active <= 1'b0;
                emitting <= 1'b0;
            end else begin
                output_row <= output_row + 4'd1;
            end
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            b_written <= '0;
        else if (start_job)
            b_written <= '0;
        else if (take_b)
            b_written[b_col] <= 1'b1;
    end

    // Bank zero's vector read port also serves the vector load phase.
    always_ff @(posedge clk) begin
        if (take_b)
            b_table[b_col] <= b_read[0] + $signed({{5{b_value[7]}}, b_value});
    end

    for (genvar lane = 0; lane < 2; lane++) begin : g_ingress
        assign input_ready[lane] = rst_n && collecting && (a_left[lane] != 7'd0)
                                && (!pending[lane] || issue[lane]);
        assign take_a[lane] = input_ready[lane] && input_valid[lane];

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                pending[lane] <= 1'b0;
                a_left[lane] <= 7'd0;
            end else if (start_job) begin
                pending[lane] <= 1'b0;
                a_left[lane] <= input_count[lane];
            end else if (take_a[lane]) begin
                pending[lane] <= 1'b1;
                a_left[lane] <= a_left[lane] - 7'd1;
            end else if (issue[lane]) begin
                pending[lane] <= 1'b0;
            end
        end

        always_ff @(posedge clk) begin
            if (take_a[lane]) begin
                pending_row[lane] <= input_row[lane];
                pending_col[lane] <= input_col[lane];
                pending_value[lane] <= input_value[lane];
            end
        end
    end

    // B sums use 13 bits, products use 21 bits, and exact row sums use 28 bits.
    for (genvar bank = 0; bank < 2; bank++) begin : g_bank
        localparam logic PARITY = (bank == 1);
        logic from_zero, from_one;
        logic [3:0] b_index;
        logic [2:0] lookup_row, product_row, read_index;
        logic signed [7:0] lookup_a;
        logic signed [12:0] lookup_b;
        logic signed [20:0] product;
        logic [7:0] row_written;
        logic signed [27:0] row_table [0:7];

        assign from_zero = issue[0] && (pending_row[0][0] == PARITY);
        assign from_one = issue[1] && (pending_row[1][0] == PARITY);
        assign b_index = ((bank == 0) && (b_left != 6'd0)) ? b_col
                       : (from_one ? pending_col[1] : pending_col[0]);
        assign b_read[bank] = b_written[b_index] ? b_table[b_index] : 13'sd0;
        assign read_index = emitting ? output_row[3:1] : product_row;
        assign row_read[bank] = row_written[read_index] ? row_table[read_index] : 28'sd0;

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                lookup_valid[bank] <= 1'b0;
                product_valid[bank] <= 1'b0;
                row_written <= '0;
            end else begin
                lookup_valid[bank] <= from_zero || from_one;
                product_valid[bank] <= lookup_valid[bank];
                if (start_job)
                    row_written <= '0;
                else if (product_valid[bank])
                    row_written[product_row] <= 1'b1;
            end
        end

        always_ff @(posedge clk) begin
            if (from_zero || from_one) begin
                lookup_row <= from_one ? pending_row[1][3:1] : pending_row[0][3:1];
                lookup_a <= from_one ? pending_value[1] : pending_value[0];
                lookup_b <= b_read[bank];
            end
            if (lookup_valid[bank]) begin
                product_row <= lookup_row;
                product <= lookup_a * lookup_b;
            end
            if (product_valid[bank])
                row_table[product_row] <= row_read[bank]
                                       + $signed({{7{product[20]}}, product});
        end
    end
endmodule
