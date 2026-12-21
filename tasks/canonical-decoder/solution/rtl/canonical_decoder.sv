module canonical_decoder (
    input logic clk, rst_n,
    input logic s_valid,
    output logic s_ready,
    input logic [7:0] s_data,
    input logic s_last,
    output logic m_valid,
    input logic m_ready,
    output logic [7:0] m_data,
    output logic done_valid,
    input logic done_ready,
    output logic [1:0] done_status,
    output logic [8:0] done_bytes
);
    typedef enum logic [2:0] {HEAD, BUILD, RUN, DRAIN, DONE} state_t;
    localparam logic [1:0] OK = 2'd0, FORMAT = 2'd1,
                           TRUNCATED = 2'd2, OVERFLOW = 2'd3;

    state_t state;
    logic input_fire, frame_retire, last_seen, last_arrives;
    logic output_pending, output_slot, drain_complete;
    logic [8:0] produced;

    logic [1:0] header_index;
    logic [31:0] header_lengths;
    logic [9:0] kraft_sum, kraft_next;
    logic bad_length, bad_length_next, header_ok;
    logic [3:0] lengths [0:7];

    logic [2:0] build_length;
    logic [6:0] build_code, build_step;
    logic [7:0] assigned_symbols, eligible, selected;
    logic [7:0] build_next;
    logic [6:0] codes [0:7];

    logic [7:0] byte0, byte1, byte2;
    logic [7:0] byte0_next, byte1_next, byte2_next;
    logic [1:0] byte_count, pop_count, bytes_after_pop;
    logic [2:0] bit_offset;
    logic buffer_push;
    logic [22:0] window_source, aligned_window;
    logic [14:0] prefix, operand_window;
    logic [7:0] operand, final_byte, shifted_final_byte;
    logic [7:0] hit;
    logic [2:0] code_length;
    logic [3:0] instruction_width;
    logic [4:0] available_bits, next_cursor, bits_after_instruction;
    logic instruction_ready, end_ok;

    logic [7:0] history [0:15];
    logic [3:0] remembered_a, copy_a, copy_read, history_read;
    logic remembered_valid, is_copy, distance_ok;
    logic [3:0] copy_b;
    logic [4:0] copy_left;
    logic [7:0] literal_data, emit_data;
    logic emit, consume, stop;
    logic [1:0] stop_status;

    function automatic logic [6:0] kraft_weight(input logic [3:0] length);
        case (length)
            4'd1: kraft_weight = 7'd64;
            4'd2: kraft_weight = 7'd32;
            4'd3: kraft_weight = 7'd16;
            4'd4: kraft_weight = 7'd8;
            4'd5: kraft_weight = 7'd4;
            4'd6: kraft_weight = 7'd2;
            4'd7: kraft_weight = 7'd1;
            default: kraft_weight = 7'd0;
        endcase
    endfunction

    assign s_ready = rst_n && ((state == HEAD) ||
                     (!last_seen && ((state == DRAIN) ||
                     (((state == BUILD) || (state == RUN)) &&
                      ((byte_count != 2'd3) || (pop_count != 2'd0))))));
    assign input_fire = s_valid && s_ready;
    assign last_arrives = input_fire && s_last;
    assign m_valid = rst_n && output_pending;
    assign output_slot = !output_pending || m_ready;
    assign drain_complete = (last_seen || last_arrives) && output_slot;
    assign done_valid = rst_n && (state == DONE);
    assign done_bytes = produced;
    assign frame_retire = done_valid && done_ready;

    assign kraft_next = kraft_sum + {3'b0, kraft_weight(s_data[7:4])}
                                  + {3'b0, kraft_weight(s_data[3:0])};
    assign bad_length_next = bad_length || s_data[7] || s_data[3];
    assign header_ok = !bad_length_next && (kraft_next == 10'd128) &&
                       (s_data[3:0] != 4'd0);

    // The builder walks code lengths in order, assigning the lowest eligible
    // symbol each cycle. Codes occupy the high bits of a seven-bit prefix.
    assign build_next = {1'b0, build_code} + {1'b0, build_step};
    for (genvar symbol = 0; symbol < 8; symbol++) begin : gen_codebook
        logic [6:0] compare_mask;

        assign lengths[symbol] = header_lengths[31 - 4*symbol -: 4];
        assign eligible[symbol] = !assigned_symbols[symbol] &&
                                  (lengths[symbol] == {1'b0, build_length});
        if (symbol == 0) begin : gen_first
            assign selected[symbol] = eligible[symbol];
        end else begin : gen_priority
            assign selected[symbol] = eligible[symbol] &&
                                      !(|eligible[symbol-1:0]);
        end

        always_ff @(posedge clk) begin
            if ((state == BUILD) && selected[symbol])
                codes[symbol] <= build_code;
        end

        for (genvar bit_index = 0; bit_index < 7; bit_index++) begin : gen_mask
            localparam logic [3:0] BIT_INDEX = 4'(bit_index);
            assign compare_mask[6-bit_index] = lengths[symbol] > BIT_INDEX;
        end
        assign hit[symbol] = (lengths[symbol] != 4'd0) &&
                            ((((prefix[14:8] ^ codes[symbol]) & compare_mask)) == 7'd0);
    end

    always_comb begin
        code_length = 3'd0;
        for (int symbol = 0; symbol < 8; symbol++)
            code_length = code_length | (lengths[symbol][2:0] & {3{hit[symbol]}});
    end

    // The byte queue advances only on complete instructions. Zero filling the
    // lookahead lets the length check handle a partial prefix at end of input.
    assign window_source = {(byte_count != 2'd0 ? byte0 : 8'd0),
                            (byte_count >= 2'd2 ? byte1 : 8'd0),
                            (byte_count == 2'd3 ? byte2[7:1] : 7'd0)};
    assign aligned_window = window_source << bit_offset;
    assign prefix = aligned_window[22:8];
    assign operand_window = prefix << code_length;
    assign operand = operand_window[14:7];
    assign instruction_width = {hit[4] | hit[5], code_length} +
                               (hit[6] ? 4'd4 : 4'd0);
    assign available_bits = {byte_count, 3'b000} - {2'b00, bit_offset};
    assign instruction_ready = (|hit) &&
                               (available_bits >= {1'b0, instruction_width});
    assign next_cursor = {2'b00, bit_offset} + {1'b0, instruction_width};
    assign bits_after_instruction = available_bits - {1'b0, instruction_width};
    assign final_byte = (byte_count == 2'd3) ? byte2 :
                        (byte_count == 2'd2) ? byte1 : byte0;
    assign shifted_final_byte = final_byte << next_cursor[2:0];
    assign end_ok = last_seen && (bits_after_instruction[4:3] == 2'd0) &&
                    ((next_cursor[2:0] == 3'd0) || (shifted_final_byte == 8'd0));

    assign pop_count = consume ? next_cursor[4:3] : 2'd0;
    assign bytes_after_pop = byte_count - pop_count;
    assign buffer_push = input_fire && ((state == BUILD) || (state == RUN));

    always_comb begin
        byte0_next = byte0;
        byte1_next = byte1;
        byte2_next = byte2;
        case (pop_count)
            2'd1: begin
                byte0_next = byte1;
                byte1_next = byte2;
            end
            2'd2: byte0_next = byte2;
            default: begin end
        endcase
        if (buffer_push) begin
            case (bytes_after_pop)
                2'd0: byte0_next = s_data;
                2'd1: byte1_next = s_data;
                2'd2: byte2_next = s_data;
                default: begin end
            endcase
        end
    end

    always_ff @(posedge clk) begin
        byte0 <= byte0_next;
        byte1 <= byte1_next;
        byte2 <= byte2_next;
        if ((state == HEAD) && input_fire)
            header_lengths <= {header_lengths[23:0], s_data};
    end

    assign is_copy = hit[5] || hit[6];
    assign copy_a = hit[5] ? operand[7:4] : remembered_a;
    assign copy_b = hit[5] ? operand[3:0] : operand[7:4];
    assign distance_ok = (hit[5] || remembered_valid) &&
                         ((|produced[8:4]) || (produced[3:0] > copy_a));
    assign history_read = (copy_left != 5'd0) ? copy_read :
                          (produced[3:0] + ~copy_a);
    assign literal_data = hit[4] ? operand :
                          {6'b0, hit[2] | hit[3], hit[1] | hit[3]};
    assign emit_data = ((copy_left != 5'd0) || is_copy) ?
                       history[history_read] : literal_data;

    always_comb begin
        emit = 1'b0;
        consume = 1'b0;
        stop = 1'b0;
        stop_status = OK;
        if (state == RUN) begin
            if (copy_left != 5'd0) begin
                if (produced[8]) begin
                    stop = 1'b1;
                    stop_status = OVERFLOW;
                end else begin
                    emit = output_slot;
                end
            end else if (instruction_ready) begin
                if (hit[7]) begin
                    stop = 1'b1;
                    stop_status = end_ok ? OK : FORMAT;
                end else if (is_copy && !distance_ok) begin
                    stop = 1'b1;
                    stop_status = FORMAT;
                end else if (produced[8]) begin
                    stop = 1'b1;
                    stop_status = OVERFLOW;
                end else begin
                    emit = output_slot;
                    consume = output_slot;
                end
            end else if (last_seen) begin
                stop = 1'b1;
                stop_status = TRUNCATED;
            end
        end
    end

    // History advances when a byte enters the output register. The register
    // can retire and refill on the same edge, including during overlap copies.
    always_ff @(posedge clk) begin
        if (emit) begin
            history[produced[3:0]] <= emit_data;
            m_data <= emit_data;
            if ((copy_left != 5'd0) || is_copy)
                copy_read <= history_read + 4'd1;
            if ((copy_left == 5'd0) && hit[5])
                remembered_a <= copy_a;
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= HEAD;
            done_status <= OK;
            last_seen <= 1'b0;
            output_pending <= 1'b0;
            produced <= 9'd0;
            header_index <= 2'd0;
            kraft_sum <= 10'd0;
            bad_length <= 1'b0;
            build_length <= 3'd1;
            build_code <= 7'd0;
            build_step <= 7'd64;
            assigned_symbols <= 8'd0;
            byte_count <= 2'd0;
            bit_offset <= 3'd0;
            copy_left <= 5'd0;
            remembered_valid <= 1'b0;
        end else begin
            if (last_arrives)
                last_seen <= 1'b1;
            if (output_slot)
                output_pending <= emit;
            if (buffer_push || (pop_count != 2'd0))
                byte_count <= bytes_after_pop + {1'b0, buffer_push};
            if (consume)
                bit_offset <= next_cursor[2:0];

            if (emit) begin
                produced <= produced + 9'd1;
                if (copy_left != 5'd0) begin
                    copy_left <= copy_left - 5'd1;
                end else if (is_copy) begin
                    copy_left <= {1'b0, copy_b} + 5'd2;
                    if (hit[5])
                        remembered_valid <= 1'b1;
                end
            end

            case (state)
                HEAD: begin
                    if (input_fire) begin
                        header_index <= header_index + 2'd1;
                        kraft_sum <= kraft_next;
                        bad_length <= bad_length_next;
                        if (header_index == 2'd3) begin
                            if (!header_ok) begin
                                done_status <= FORMAT;
                                state <= s_last ? DONE : DRAIN;
                            end else if (s_last) begin
                                done_status <= TRUNCATED;
                                state <= DONE;
                            end else begin
                                state <= BUILD;
                            end
                        end else if (s_last) begin
                            done_status <= TRUNCATED;
                            state <= DONE;
                        end
                    end
                end
                BUILD: begin
                    if (|selected) begin
                        assigned_symbols <= assigned_symbols | selected;
                        build_code <= build_next[6:0];
                        if (build_next[7])
                            state <= RUN;
                    end
                    if ((eligible & ~selected) == 8'd0) begin
                        build_length <= build_length + 3'd1;
                        build_step <= build_step >> 1;
                    end
                end
                RUN: begin
                    if (stop) begin
                        done_status <= stop_status;
                        state <= drain_complete ? DONE : DRAIN;
                    end
                end
                DRAIN: begin
                    if (drain_complete)
                        state <= DONE;
                end
                DONE: begin
                    if (frame_retire) begin
                        state <= HEAD;
                        last_seen <= 1'b0;
                        produced <= 9'd0;
                        header_index <= 2'd0;
                        kraft_sum <= 10'd0;
                        bad_length <= 1'b0;
                        build_length <= 3'd1;
                        build_code <= 7'd0;
                        build_step <= 7'd64;
                        assigned_symbols <= 8'd0;
                        byte_count <= 2'd0;
                        bit_offset <= 3'd0;
                        copy_left <= 5'd0;
                        remembered_valid <= 1'b0;
                    end
                end
                default: state <= HEAD;
            endcase
        end
    end
endmodule
