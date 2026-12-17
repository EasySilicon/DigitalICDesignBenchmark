module packet_reassembly (
    input logic clk, rst_n, tick,
    input logic s_valid,
    output logic s_ready,
    input logic [1:0] s_id,
    input logic [3:0] s_tag,
    input logic s_open,
    input logic [7:0] s_seq,
    input logic [31:0] s_data,
    input logic [3:0] s_keep,
    input logic s_end,
    output logic m_valid,
    input logic m_ready,
    output logic [1:0] m_id,
    output logic [3:0] m_tag,
    output logic [1:0] m_status,
    output logic [15:0] m_data,
    output logic [1:0] m_keep,
    output logic m_last,
    output logic [7:0] m_crc
);
    localparam logic [2:0] IDLE          = 3'b000;
    localparam logic [2:0] COLLECTING    = 3'b001;
    localparam logic [2:0] SEALED_OK     = 3'b100;
    localparam logic [2:0] SEALED_FORMAT = 3'b101;
    localparam logic [2:0] SEALED_CLASH  = 3'b110;
    localparam logic [2:0] SEALED_TIMER  = 3'b111;

    logic [2:0] state [0:3];
    logic [3:0] tag [0:3];
    logic [7:0] base_seq [0:3];
    logic [15:0] present [0:3];
    logic length_known [0:3];
    logic [3:0] last_position [0:3];
    logic [2:0] idle_ticks [0:3];

    logic open_fire, fragment_match;
    logic [7:0] offset;
    logic [3:0] base_group_select, next_group_select;
    logic base_group_valid, next_group_valid;
    logic [1:0] highest_lane;
    logic [3:0] declared_last, effective_last;
    logic effective_known;
    logic [15:0] old_present, fragment_positions, merged_positions, length_mask;
    logic [3:0] invalid_bank, conflicting_bank;
    logic format_error, conflict, complete, progress;

    logic [3:0] sealed_ids, from_pointer, candidates;
    logic [1:0] pointer, arb_id, selected_id;
    logic locked;
    logic [2:0] beat_index;
    logic [7:0] crc_state;
    logic [3:0] output_row;
    logic [31:0] output_word;
    logic [15:0] output_pair;
    logic [2:0] output_state;
    logic [3:0] output_last;
    logic output_ok, last_pair, has_high_byte, output_fire, retire;
    logic [7:0] crc_low_input;

    assign s_ready = rst_n && (!s_open || state[s_id] == IDLE);
    assign open_fire = s_valid && s_ready && s_open;
    assign fragment_match = rst_n && s_valid && !s_open &&
                            state[s_id] == COLLECTING && tag[s_id] == s_tag;

    assign offset = s_seq - base_seq[s_id];
    assign old_present = present[s_id];
    assign base_group_select = 4'b0001 << offset[3:2];
    assign next_group_select = {base_group_select[2:0], base_group_select[3]};
    assign base_group_valid = offset[7:4] == 4'd0;
    // The incremented group can also wrap from positions 252..255 to zero.
    assign next_group_valid = (offset[7:2] < 6'd3) || (&offset[7:2]);

    always_comb begin
        casez (s_keep)
            4'b1???: highest_lane = 2'd3;
            4'b01??: highest_lane = 2'd2;
            4'b001?: highest_lane = 2'd1;
            default: highest_lane = 2'd0;
        endcase
    end

    assign declared_last = offset[3:0] + {2'b00, highest_lane};
    assign effective_last = s_end ? declared_last : last_position[s_id];
    assign effective_known = s_end || length_known[s_id];
    assign merged_positions = old_present | fragment_positions;

    for (genvar pos = 0; pos < 16; pos++) begin : g_length_mask
        localparam logic [3:0] POSITION = pos;
        assign length_mask[pos] = POSITION <= effective_last;
    end

    assign format_error = (s_keep == 4'b0000) || (|invalid_bank) ||
                          (s_end && length_known[s_id] &&
                           declared_last != last_position[s_id]) ||
                          (effective_known && (|(merged_positions & ~length_mask)));
    assign conflict = |conflicting_bank;
    assign complete = effective_known && ((merged_positions & length_mask) == length_mask);
    assign progress = (s_end && !length_known[s_id]) ||
                      (|(fragment_positions & ~old_present));

    // Each group contains four consecutive positions in separate byte banks.
    // A fragment can touch each bank at most once, even across sequence wrap.
    for (genvar bank = 0; bank < 4; bank++) begin : g_bank
        localparam logic [1:0] BANK = bank;
        logic [7:0] payload [0:15];
        logic [1:0] source_lane;
        logic [3:0] group_select, bank_present;
        logic use_next, position_valid, lane_kept, already_present;
        logic [7:0] incoming_byte, stored_byte;
        logic [15:0] fragment_select, output_select;

        assign source_lane = BANK - offset[1:0];
        assign use_next = BANK < offset[1:0];
        assign group_select = use_next ? next_group_select : base_group_select;
        assign position_valid = use_next ? next_group_valid : base_group_valid;
        assign lane_kept = s_keep[source_lane];
        assign incoming_byte = s_data[8*source_lane +: 8];
        assign already_present = |(bank_present & group_select);
        assign invalid_bank[bank] = lane_kept && !position_valid;
        assign conflicting_bank[bank] = lane_kept && position_valid &&
                                       already_present && (stored_byte != incoming_byte);

        for (genvar grp = 0; grp < 4; grp++) begin : g_group
            assign bank_present[grp] = old_present[4*grp + bank];
            assign fragment_positions[4*grp + bank] = group_select[grp] &&
                                                       lane_kept && position_valid;
        end

        for (genvar row = 0; row < 16; row++) begin : g_row
            localparam logic [1:0] ROW_ID = row / 4;
            localparam int ROW_GROUP = row % 4;
            localparam logic [3:0] ROW_ADDRESS = row;
            assign fragment_select[row] = (s_id == ROW_ID) && group_select[ROW_GROUP];
            assign output_select[row] = output_row == ROW_ADDRESS;

            always_ff @(posedge clk) begin
                if (fragment_match && lane_kept && position_valid &&
                    !already_present && fragment_select[row])
                    payload[row] <= incoming_byte;
            end
        end

        for (genvar b = 0; b < 8; b++) begin : g_read_bit
            logic [15:0] fragment_bits, output_bits;
            for (genvar row = 0; row < 16; row++) begin : g_read_row
                assign fragment_bits[row] = payload[row][b] & fragment_select[row];
                assign output_bits[row] = payload[row][b] & output_select[row];
            end
            assign stored_byte[b] = |fragment_bits;
            assign output_word[8*bank + b] = |output_bits;
        end
    end

    for (genvar id = 0; id < 4; id++) begin : g_packet
        localparam logic [1:0] ID = id;
        logic start_packet, take_fragment, finish_packet, refresh_timer;

        assign start_packet = open_fire && s_id == ID;
        assign take_fragment = fragment_match && s_id == ID;
        assign finish_packet = retire && selected_id == ID;
        assign refresh_timer = take_fragment && progress;
        assign sealed_ids[id] = state[id][2];

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                state[id] <= IDLE;
            end else if (start_packet) begin
                state[id] <= COLLECTING;
            end else if (finish_packet) begin
                state[id] <= IDLE;
            end else if (state[id] == COLLECTING) begin
                if (take_fragment && format_error)
                    state[id] <= SEALED_FORMAT;
                else if (take_fragment && conflict)
                    state[id] <= SEALED_CLASH;
                else if (take_fragment && complete)
                    state[id] <= SEALED_OK;
                else if (tick && !refresh_timer && idle_ticks[id] == 3'd7)
                    state[id] <= SEALED_TIMER;
            end
        end

        // Opening a packet initializes its metadata before it can be read.
        // Payload bytes are initialized by their first accepted write.
        always_ff @(posedge clk) begin
            if (start_packet) begin
                tag[id] <= s_tag;
                base_seq[id] <= s_seq;
                present[id] <= 16'd0;
                length_known[id] <= 1'b0;
            end else if (take_fragment) begin
                present[id] <= present[id] | fragment_positions;
                if (s_end) begin
                    length_known[id] <= 1'b1;
                    last_position[id] <= declared_last;
                end
            end

            if (start_packet || refresh_timer)
                idle_ticks[id] <= 3'd0;
            else if (tick && state[id] == COLLECTING)
                idle_ticks[id] <= idle_ticks[id] + 3'd1;
        end
    end

    always_comb begin
        case (pointer)
            2'd0: from_pointer = sealed_ids;
            2'd1: from_pointer = sealed_ids & 4'b1110;
            2'd2: from_pointer = sealed_ids & 4'b1100;
            default: from_pointer = sealed_ids & 4'b1000;
        endcase
        candidates = (|from_pointer) ? from_pointer : sealed_ids;
        casez (candidates)
            4'b???1: arb_id = 2'd0;
            4'b??10: arb_id = 2'd1;
            4'b?100: arb_id = 2'd2;
            4'b1000: arb_id = 2'd3;
            default: arb_id = 2'd0;
        endcase
    end

    assign m_valid = rst_n && (|sealed_ids);
    assign selected_id = locked ? pointer : arb_id;
    assign output_state = state[selected_id];
    assign output_last = last_position[selected_id];
    assign output_ok = m_valid && output_state == SEALED_OK;
    assign last_pair = beat_index == output_last[3:1];
    assign has_high_byte = !last_pair || output_last[0];
    assign output_row = {selected_id, beat_index[2:1]};
    assign output_pair = beat_index[0] ? output_word[31:16] : output_word[15:0];

    assign m_id = m_valid ? selected_id : 2'd0;
    assign m_tag = m_valid ? tag[selected_id] : 4'd0;
    assign m_status = m_valid ? output_state[1:0] : 2'd0;
    assign m_last = m_valid && (!output_ok || last_pair);
    assign m_keep = {output_ok && has_high_byte, output_ok};
    assign m_data[7:0] = output_ok ? output_pair[7:0] : 8'd0;
    assign m_data[15:8] = (output_ok && has_high_byte) ? output_pair[15:8] : 8'd0;
    assign crc_low_input = crc_state ^ output_pair[7:0];
    assign m_crc = !output_ok ? 8'd0 :
                   has_high_byte ? crc_two({output_pair[15:8], crc_low_input}) :
                                   crc_one(crc_low_input);
    assign output_fire = m_valid && m_ready;
    assign retire = output_fire && m_last;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pointer <= 2'd0;
            locked <= 1'b0;
            beat_index <= 3'd0;
            crc_state <= 8'd0;
        end else if (m_valid) begin
            if (retire) begin
                pointer <= selected_id + 2'd1;
                locked <= 1'b0;
                beat_index <= 3'd0;
                crc_state <= 8'd0;
            end else begin
                if (!locked) begin
                    pointer <= selected_id;
                    locked <= 1'b1;
                end
                if (output_fire) begin
                    beat_index <= beat_index + 3'd1;
                    crc_state <= m_crc;
                end
            end
        end
    end

    // Parallel XOR forms of the non-reflected CRC-8 polynomial 0x07.
    function automatic logic [7:0] crc_one(input logic [7:0] x);
        crc_one[0] = ^(x & 8'hc1);
        crc_one[1] = ^(x & 8'h43);
        crc_one[2] = ^(x & 8'h47);
        crc_one[3] = ^(x & 8'h8e);
        crc_one[4] = ^(x & 8'h1c);
        crc_one[5] = ^(x & 8'h38);
        crc_one[6] = ^(x & 8'h70);
        crc_one[7] = ^(x & 8'he0);
    endfunction

    function automatic logic [7:0] crc_two(input logic [15:0] x);
        crc_two[0] = ^(x & 16'hc151);
        crc_two[1] = ^(x & 16'h43f2);
        crc_two[2] = ^(x & 16'h47b5);
        crc_two[3] = ^(x & 16'h8e6a);
        crc_two[4] = ^(x & 16'h1cd5);
        crc_two[5] = ^(x & 16'h38aa);
        crc_two[6] = ^(x & 16'h7054);
        crc_two[7] = ^(x & 16'he0a8);
    endfunction
endmodule
