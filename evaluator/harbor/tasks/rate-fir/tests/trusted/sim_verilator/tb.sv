module tb;
    logic clk = 0;
    always #5 clk = ~clk;
    logic rst_n = 0;
    logic cfg_valid, cfg_ready;
    logic [1:0] cfg_op;
    logic [2:0] cfg_index;
    logic signed [11:0] cfg_value;
    logic in_valid, in_ready;
    logic signed [11:0] in_sample;
    logic out_valid, out_ready;
    logic signed [15:0] out_sample;
    rate_fir dut (.*);

    int coeff[8], shadow[8], committed_coef[8], delay_line[7];
    int active_factor, shadow_factor, committed_factor, until_emit;
    bit pending_config, was_blocked;
    logic signed [15:0] held_output;
    int expected[$];
    int cycles, first_in, last_out, received, produced;

    int samples[256];
    int plan_count;
    int plan_after[64];
    logic [1:0] plan_op[64];
    logic [2:0] plan_index[64];
    logic signed [11:0] plan_value[64];
    int unsigned seed = 32'h8d409bbb;
    int completed, perf_cycles;

    function automatic int unsigned random_word();
        seed = (seed * 32'd1664525) + 32'd1013904223;
        return seed ^ (seed >> 11);
    endfunction

    function automatic int reference_round(input int fixed_sum);
        int q, remainder;
        q = fixed_sum / 256;
        remainder = fixed_sum % 256;
        if (remainder > 128 || (remainder == 128 && q[0])) q++;
        if (remainder < -128 || (remainder == -128 && q[0])) q--;
        if (q > 32767) return 32767;
        if (q < -32768) return -32768;
        return q;
    endfunction

    always @(posedge clk) begin
        cycles++;
        if (!rst_n) begin
            if (cfg_ready || in_ready || out_valid)
                $fatal(1, "DUT handshake active during reset");
            foreach (coeff[i]) begin
                coeff[i] = i == 0 ? 256 : 0;
                shadow[i] = coeff[i];
                committed_coef[i] = coeff[i];
            end
            foreach (delay_line[i]) delay_line[i] = 0;
            active_factor = 1;
            shadow_factor = 1;
            committed_factor = 1;
            until_emit = 0;
            pending_config = 0;
            was_blocked = 0;
            held_output = '0;
            expected.delete();
            first_in = -1;
            last_out = -1;
            received = 0;
            produced = 0;
        end else begin
            if (was_blocked && (!out_valid || out_sample !== held_output))
                $fatal(1, "result changed during backpressure");
            was_blocked = out_valid && !out_ready;
            held_output = out_sample;

            if (in_valid && in_ready) begin
                if (first_in < 0) first_in = cycles;
                received++;
                if (pending_config) begin
                    foreach (coeff[i]) coeff[i] = committed_coef[i];
                    active_factor = committed_factor;
                    until_emit = 0;
                    pending_config = 0;
                end
                if (until_emit == 0) begin
                    int sum;
                    sum = coeff[0] * int'(in_sample);
                    for (int i = 1; i < 8; i++) sum += coeff[i] * delay_line[i-1];
                    expected.push_back(reference_round(sum));
                    until_emit = active_factor - 1;
                end else until_emit--;
                for (int i = 6; i > 0; i--) delay_line[i] = delay_line[i-1];
                delay_line[0] = int'(in_sample);
            end
            if (out_valid) begin
                if (expected.size() == 0) $fatal(1, "spurious output");
                if (int'(out_sample) != expected[0])
                    $fatal(1, "output #%0d got %0d expected %0d", produced, out_sample, expected[0]);
                if (out_ready) begin
                    int discard;
                    discard = expected.pop_front();
                    produced++;
                    last_out = cycles;
                end
            end
            if (cfg_valid && cfg_ready) begin
                case (cfg_op)
                    2'd0: shadow[cfg_index] = int'(cfg_value);
                    2'd1: shadow_factor = int'(cfg_value);
                    2'd2: begin
                        if (pending_config) $fatal(1, "second pending commit accepted");
                        foreach (committed_coef[i]) committed_coef[i] = shadow[i];
                        committed_factor = shadow_factor;
                        pending_config = 1;
                    end
                    default: $fatal(1, "invalid test config");
                endcase
            end
        end
    end

    task automatic reset_dut();
        @(negedge clk);
        rst_n = 0;
        cfg_valid = 0;
        in_valid = 0;
        out_ready = 0;
        repeat (3) @(posedge clk);
        @(negedge clk);
        rst_n = 1;
        plan_count = 0;
    endtask

    task automatic add_event(input int after_sample, op, index, value);
        plan_after[plan_count] = after_sample;
        plan_op[plan_count] = 2'(op);
        plan_index[plan_count] = 3'(index);
        plan_value[plan_count] = 12'(value);
        plan_count++;
    endtask

    task automatic load_perf_config(input int factor);
        int taps[8];
        taps = '{172, -56, 218, 7, -174, 205, -187, 41};
        foreach (taps[i]) add_event(0, 0, i, taps[i]);
        add_event(0, 1, 0, factor);
        add_event(0, 2, 0, 0);
    endtask

    task automatic uniform_config(input int coeff_value, factor);
        for (int i = 0; i < 8; i++) add_event(0, 0, i, coeff_value);
        add_event(0, 1, 0, factor);
        add_event(0, 2, 0, 0);
    endtask

    task automatic random_samples(input int n);
        for (int i = 0; i < n; i++) samples[i] = int'(random_word() % 4096) - 2048;
    endtask

    task automatic run_stream(input string label_text, input int n, prefill, mode);
        int sent, configured, quiet_steps;
        sent = 0;
        configured = 0;
        quiet_steps = 0;
        for (int step = 0; step < 1800; step++) begin
            if (!cfg_valid && configured < plan_count && sent >= plan_after[configured]) begin
                cfg_valid = 1;
                cfg_op = plan_op[configured];
                cfg_index = plan_index[configured];
                cfg_value = plan_value[configured];
            end
            if (!in_valid && sent < n && configured >= prefill &&
                (mode != 0 || random_word() % 5 != 0)) begin
                in_valid = 1;
                in_sample = 12'(samples[sent]);
            end
            out_ready = mode != 0 || (step % 61 > 22 && random_word() % 4 != 0);
            @(posedge clk);
            begin
                bit input_accepted, config_accepted;
                input_accepted = in_valid && in_ready;
                config_accepted = cfg_valid && cfg_ready;
                if (input_accepted) sent++;
                if (config_accepted) configured++;
                @(negedge clk);
                if (input_accepted) in_valid = 0;
                if (config_accepted) cfg_valid = 0;
            end
            if (sent == n && configured == plan_count && expected.size() == 0 && !out_valid)
                quiet_steps++;
            else quiet_steps = 0;
            if (quiet_steps == 9) begin
                if (received != n || produced < 1 || last_out < first_in)
                    $fatal(1, "%s missing transactions", label_text);
                if (mode == 1 && last_out - first_in + 1 > 69)
                    $fatal(1, "default full-rate throughput bound exceeded");
                if (mode == 2) perf_cycles += last_out - first_in + 1;
                completed++;
                return;
            end
        end
        $fatal(1, "%s timeout", label_text);
    endtask

    task automatic drive_one_cfg(input int op, index, value);
        @(negedge clk);
        cfg_valid = 1;
        cfg_op = 2'(op);
        cfg_index = 3'(index);
        cfg_value = 12'(value);
        for (int repeats = 0; repeats < 90; repeats++) begin
            @(posedge clk);
            if (cfg_ready) begin
                @(negedge clk);
                cfg_valid = 0;
                return;
            end
        end
        $fatal(1, "config not accepted in reset setup");
    endtask

    initial begin
        int selected;
        if (!$value$plusargs("case=%d", selected)) selected = -1;
        if (selected < -1 || selected >= 10) $fatal(1, "unknown case");
        for (int test_id = 0; test_id < 10; test_id++) begin
            if (selected >= 0 && selected != test_id) continue;
            seed = 32'h8d409bbb ^ 32'(test_id * 8191);
            reset_dut();
            case (test_id)
                0: begin
                    random_samples(64);
                    run_stream("reset_default_full_rate", 64, 0, 1);
                end
                1: begin
                    add_event(0, 0, 0, 128);
                    add_event(0, 2, 0, 0);
                    samples[0] = 1; samples[1] = 3; samples[2] = 5;
                    samples[3] = -1; samples[4] = -3; samples[5] = -5;
                    samples[6] = 2; samples[7] = -2;
                    run_stream("ties_to_even_positive_and_negative", 8, 2, 0);
                end
                2: begin
                    uniform_config(2047, 1);
                    for (int i = 0; i < 28; i++) samples[i] = i < 14 ? 2047 : -2048;
                    run_stream("signed_saturation_both_limits", 28, 10, 0);
                end
                3: begin
                    random_samples(95);
                    add_event(3, 0, 5, -138);
                    add_event(3, 1, 0, 4);
                    add_event(3, 2, 0, 0);
                    add_event(22, 0, 5, 333);
                    add_event(25, 2, 0, 0);
                    add_event(39, 0, 0, -877);
                    add_event(40, 1, 0, 2);
                    add_event(45, 2, 0, 0);
                    run_stream("configuration_and_input_interleave", 95, 0, 0);
                end
                4: begin
                    random_samples(83);
                    load_perf_config(8);
                    add_event(14, 0, 6, 883);
                    add_event(18, 2, 0, 0);
                    add_event(55, 1, 0, 3);
                    add_event(56, 2, 0, 0);
                    run_stream("phase8_shadow_write_and_partial_update", 83, 10, 0);
                end
                5: begin
                    random_samples(132);
                    for (int epoch = 0; epoch < 6; epoch++) begin
                        for (int tap = 0; tap < 6; tap++)
                            add_event(epoch * 19, 0, int'(random_word() % 8),
                                      int'(random_word() % 4096) - 2048);
                        add_event(epoch * 19, 1, 0, 1 + int'(random_word() % 8));
                        add_event(epoch * 19, 2, 0, 0);
                    end
                    run_stream("random_shadow_transactions", 132, 8, 0);
                end
                6: begin
                    out_ready = 0;
                    in_sample = 12'sd79;
                    in_valid = 1;
                    begin
                        bit first_accepted;
                        first_accepted = 0;
                        for (int attempt_index = 0; attempt_index < 30; attempt_index++) begin
                            @(posedge clk);
                            if (in_ready) begin
                                first_accepted = 1;
                                break;
                            end
                        end
                        if (!first_accepted) $fatal(1, "could not establish reset with blocked result");
                    end
                    @(negedge clk);
                    in_valid = 0;
                    drive_one_cfg(0, 0, -617);
                    drive_one_cfg(2, 0, 0);
                    repeat (6) @(posedge clk);
                    if (!out_valid || !pending_config) $fatal(1, "reset test missing in-flight state");
                    reset_dut();
                    random_samples(37);
                    run_stream("reset_drops_pending_config_and_results", 37, 0, 0);
                end
                7: begin
                    random_samples(107);
                    uniform_config(-1841, 3);
                    add_event(25, 1, 0, 1);
                    add_event(25, 2, 0, 0);
                    add_event(49, 0, 7, 2047);
                    add_event(49, 1, 0, 7);
                    add_event(50, 2, 0, 0);
                    run_stream("repeated_phase_restart_with_backpressure", 107, 10, 0);
                end
                8: begin
                    load_perf_config(1);
                    for (int i = 0; i < 128; i++) samples[i] = ((529*i + 37) % 4096) - 2048;
                    run_stream("fixed_performance_d1", 128, 10, 2);
                end
                9: begin
                    load_perf_config(2);
                    for (int i = 0; i < 128; i++) samples[i] = ((719*i + 103) % 4096) - 2048;
                    run_stream("fixed_performance_d2", 128, 10, 2);
                end
                default: $fatal(1, "test selector overflow");
            endcase
        end
        if (completed != (selected < 0 ? 10 : 1) || (selected == -1 && perf_cycles <= 0))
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
