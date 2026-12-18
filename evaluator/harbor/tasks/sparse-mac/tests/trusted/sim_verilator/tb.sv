module tb;
    logic clk = 0;
    always #5 clk = ~clk;
    logic rst_n = 0;
    logic job_valid, job_ready;
    logic [4:0] job_rows;
    logic [5:0] job_b_count;
    logic [6:0] job_a0_count, job_a1_count;
    logic b_valid, b_ready;
    logic [3:0] b_col;
    logic signed [7:0] b_value;
    logic a0_valid, a0_ready, a1_valid, a1_ready;
    logic [3:0] a0_row, a0_col, a1_row, a1_col;
    logic signed [7:0] a0_value, a1_value;
    logic out_valid, out_ready, out_last;
    logic [3:0] out_row;
    logic signed [15:0] out_value;
    sparse_mac dut (.*);

    typedef struct packed {
        logic [3:0] row, col;
        logic signed [7:0] val;
    } item;
    item a [2][64];
    item b [32];
    int signed expected [16];
    int unsigned seed = 32'h5190a38c;
    int completed, perf_cycles;

    function automatic int unsigned random_word();
        seed = (seed * 32'd1664525) + 32'd1013904223;
        return seed ^ (seed >> 11);
    endfunction

    function automatic item make_item(input int row, input int col, input int val);
        return {4'(row), 4'(col), 8'(val)};
    endfunction

    task automatic reset_dut();
        @(negedge clk);
        rst_n = 0;
        job_valid = 0;
        b_valid = 0;
        a0_valid = 0;
        a1_valid = 0;
        out_ready = 0;
        repeat (2) @(posedge clk);
        if (job_ready || b_ready || a0_ready || a1_ready || out_valid)
            $fatal(1, "DUT handshake active during reset");
        @(negedge clk);
        rst_n = 1;
    endtask

    task automatic start_job(input int rows, bc, ac0, ac1);
        @(negedge clk);
        job_valid = 1;
        job_rows = 5'(rows);
        job_b_count = 6'(bc);
        job_a0_count = 7'(ac0);
        job_a1_count = 7'(ac1);
        for (int timeout = 0; timeout < 40; timeout++) begin
            @(posedge clk);
            if (job_ready) begin
                @(negedge clk);
                job_valid = 0;
                return;
            end
        end
        $fatal(1, "job never accepted");
    endtask

    task automatic run_job(input string label_text, input int rows, bc, ac0, ac1,
                           input int mode);
        int signed vector_sum [16];
        int limit [2];
        int index [2];
        int ib, got_rows, first_a, last_a;
        logic held;
        logic [20:0] held_payload;
        limit = '{ac0, ac1};
        index = '{0, 0};
        ib = 0;
        got_rows = 0;
        first_a = -1;
        last_a = -1;
        held = 0;
        held_payload = '0;
        foreach (vector_sum[column]) vector_sum[column] = 0;
        foreach (expected[row]) expected[row] = 0;
        for (int i = 0; i < bc; i++) vector_sum[b[i].col] += int'(b[i].val);
        for (int lane = 0; lane < 2; lane++)
            for (int i = 0; i < limit[lane]; i++)
                expected[a[lane][i].row] += int'(a[lane][i].val) * vector_sum[a[lane][i].col];
        foreach (expected[row]) begin
            if (expected[row] > 32767) expected[row] = 32767;
            if (expected[row] < -32768) expected[row] = -32768;
        end
        start_job(rows, bc, ac0, ac1);
        for (int cycle = 1; cycle <= 1200; cycle++) begin
            // B waits for both lanes in mode 2. Mode 1 measures a preloaded vector.
            if (!b_valid && ib < bc && (mode != 2 || (index[0] != 0 && index[1] != 0))
                && (mode != 0 || (random_word() % 5) != 0)) begin
                b_valid = 1;
                b_col = b[ib].col;
                b_value = b[ib].val;
            end
            if (!a0_valid && index[0] < ac0 && (mode != 1 || ib == bc)
                && (mode != 0 || (random_word() % 4) != 0)) begin
                a0_valid = 1;
                {a0_row, a0_col, a0_value} = a[0][index[0]];
            end
            if (!a1_valid && index[1] < ac1 && (mode != 1 || ib == bc)
                && (mode != 0 || (random_word() % 3) != 0)) begin
                a1_valid = 1;
                {a1_row, a1_col, a1_value} = a[1][index[1]];
            end
            out_ready = mode != 0 || (cycle > 80 && (random_word() % 4) == 0);
            @(posedge clk);
            if (job_ready) $fatal(1, "%s accepted another job while active", label_text);
            if (held && (!out_valid || {out_last, out_row, out_value} != held_payload))
                $fatal(1, "%s unstable blocked result", label_text);
            held = out_valid && !out_ready;
            held_payload = {out_last, out_row, out_value};
            if (out_valid && (index[0] != ac0 || index[1] != ac1 || ib != bc))
                $fatal(1, "%s output before all three operands complete", label_text);
            if (out_valid && out_ready) begin
                if (int'(out_row) != got_rows || int'(out_value) != expected[got_rows]
                    || out_last != (got_rows == rows-1))
                    $fatal(1, "%s row %0d: got %0d/%0d, expected %0d",
                           label_text, got_rows, out_row, out_value, expected[got_rows]);
                got_rows++;
                if (got_rows == rows) begin
                    if (mode == 1 && (first_a < 0 || last_a - first_a + 1 > 40))
                        $fatal(1, "%s dual-bank throughput bound exceeded", label_text);
                    if (mode == 3) perf_cycles = cycle;
                    completed++;
                    @(negedge clk);
                    out_ready = 1;
                    @(posedge clk);
                    if (out_valid) $fatal(1, "%s produced extra result", label_text);
                    return;
                end
            end
            begin
                bit hit0, hit1, hitb;
                hit0 = a0_valid && a0_ready;
                hit1 = a1_valid && a1_ready;
                hitb = b_valid && b_ready;
                if (hit0) index[0]++;
                if (hit1) index[1]++;
                if (hitb) ib++;
                if (hit0 || hit1) begin
                    if (first_a == -1) first_a = cycle;
                    last_a = cycle;
                end
                @(negedge clk);
                if (hit0) a0_valid = 0;
                if (hit1) a1_valid = 0;
                if (hitb) b_valid = 0;
            end
        end
        $fatal(1, "%s timeout", label_text);
    endtask

    task automatic random_items(input int rows);
        for (int i = 0; i < 32; i++)
            b[i] = make_item(0, int'(random_word() % 16), int'(random_word() % 256) - 128);
        for (int lane = 0; lane < 2; lane++)
            for (int i = 0; i < 64; i++)
                a[lane][i] = make_item(int'(random_word() % 32) % rows,
                    int'(random_word() % 16), int'(random_word() % 256) - 128);
    endtask

    initial begin
        int selected;
        if (!$value$plusargs("case=%d", selected)) selected = -1;
        if (selected < -1 || selected >= 11) $fatal(1, "unknown case");
        for (int test_id = 0; test_id < 11; test_id++) begin
            if (selected >= 0 && selected != test_id) continue;
            seed = 32'h5190a38c ^ 32'(test_id * 8191);
            reset_dut();
            case (test_id)
                0: run_job("empty", 16, 0, 0, 0, 0);
                1: begin
                    for (int i = 0; i < 16; i++) b[i] = make_item(0, i, i-7);
                    for (int i = 0; i < 32; i++) begin
                        a[0][i] = make_item(2*(i%8), i%16, 2*i-21);
                        a[1][i] = make_item(2*(i%8)+1, 15-i%16, 61-3*i);
                    end
                    run_job("dual_bank_throughput", 16, 16, 32, 32, 1);
                end
                2: begin
                    random_items(16);
                    run_job("b_waits_for_both_a_and_duplicates", 16, 32, 27, 24, 2);
                end
                3: begin
                    for (int i = 0; i < 32; i++) b[i] = make_item(0, 3, -128);
                    for (int i = 0; i < 64; i++) begin
                        a[0][i] = make_item(0, 3, -128);
                        a[1][i] = make_item(1, 3, 127);
                    end
                    run_job("wide_intermediate_and_both_limits", 3, 32, 64, 64, 0);
                end
                4: begin
                    for (int i = 0; i < 32; i++) b[i] = make_item(0, 3, -128);
                    for (int i = 0; i < 64; i++) begin
                        a[0][i] = make_item(3, 3, i < 32 ? -126 : 126);
                        a[1][i] = make_item(3, 3, i == 63 ? -1 : 0);
                    end
                    run_job("same_bank_cancellation", 7, 32, 64, 64, 0);
                end
                5: begin
                    random_items(13);
                    run_job("mixed_stalls_full", 13, 29, 64, 53, 0);
                end
                6: begin
                    random_items(5);
                    run_job("uneven_lanes", 5, 19, 0, 63, 0);
                end
                7: begin
                    random_items(8);
                    run_job("implicit_zero_vector", 8, 0, 20, 33, 0);
                end
                8: begin
                    start_job(2, 0, 0, 0);
                    out_ready = 0;
                    repeat (7) @(posedge clk);
                    if (!out_valid) $fatal(1, "failed to establish blocked reset test");
                    reset_dut();
                    random_items(1);
                    run_job("reset_drops_old_result", 1, 5, 7, 14, 0);
                end
                9: begin
                    random_items(16);
                    run_job("fixed_performance", 16, 32, 64, 64, 3);
                end
                10: begin
                    b[0] = make_item(0, 3, 31);
                    a[0][0] = make_item(0, 3, 17);
                    run_job("nonzero_setup_job", 1, 1, 1, 0, 0);
                    completed--;
                    run_job("back_to_back_no_stale_state", 16, 0, 0, 0, 0);
                end
                default: $fatal(1, "test selector overflow");
            endcase
        end
        if (completed != (selected < 0 ? 11 : 1) || (selected == -1 && perf_cycles <= 0))
            $fatal(1, "missing coverage");
        if (selected == -1) $display("PERF_CYCLES %0d", perf_cycles);
        $display("PASS %0d", completed);
        $finish;
    end

    initial begin
        #200000;
        $fatal(1, "simulation watchdog");
    end
endmodule
