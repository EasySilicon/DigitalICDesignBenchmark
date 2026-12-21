module lz_stream_decoder (
    input  logic        clk, rst_n,
    input  logic        s_valid,
    output logic        s_ready,
    input  logic [7:0]  s_data,
    input  logic        s_last,
    output logic        m_valid,
    input  logic        m_ready,
    output logic [7:0]  m_data,
    output logic        done_valid,
    input  logic        done_ready,
    output logic [1:0]  done_status,
    output logic [10:0] done_bytes
);
    localparam logic [1:0] STATUS_OK       = 2'd0;
    localparam logic [1:0] STATUS_FORMAT   = 2'd1;
    localparam logic [1:0] STATUS_SHORT    = 2'd2;
    localparam logic [1:0] STATUS_LIMIT    = 2'd3;

    typedef enum logic [2:0] {
        OPCODE, LITERAL, DISTANCE, REPEAT_ARG,
        COPY_BYTES, REPEAT_BYTES, DRAIN, REPORT
    } state_t;

    state_t state;
    logic [10:0] byte_count;
    logic [6:0] remaining_minus_one;
    logic [5:0] copy_index;
    logic [7:0] repeat_byte;
    logic       operand_last;
    logic       at_limit, bad_distance;
    logic       input_fire, output_fire;

    logic [7:0] history [0:63];
    logic [7:0] write_group, write_slot, read_slot;
    logic [7:0] group_data [0:7];
    logic [7:0] copy_byte;

    assign at_limit = byte_count[10];
    assign bad_distance = (s_data == 8'd0) || (s_data > 8'd64) ||
                          ((byte_count[10:6] == 5'd0) &&
                           (s_data[6:0] > {1'b0, byte_count[5:0]}));

    always_comb begin
        s_ready = 1'b0;
        if (rst_n) begin
            case (state)
                OPCODE, DISTANCE, REPEAT_ARG, DRAIN: s_ready = 1'b1;
                LITERAL: s_ready = at_limit || m_ready;
                default: s_ready = 1'b0;
            endcase
        end
    end

    assign input_fire = s_valid && s_ready;
    assign m_valid = rst_n && !at_limit &&
                     ((state == LITERAL && s_valid) ||
                      state == COPY_BYTES || state == REPEAT_BYTES);
    assign output_fire = m_valid && m_ready;
    assign m_data = copy_byte |
                    (repeat_byte & {8{state == REPEAT_BYTES}}) |
                    (s_data & {8{state == LITERAL}});

    assign done_valid = rst_n && state == REPORT;
    assign done_bytes = byte_count;

    // Split the read and write decoders into groups of eight entries.
    // A distance of 64 reads the current write slot before the clock edge.
    for (genvar group = 0; group < 8; group++) begin : gen_group
        localparam logic [2:0] GROUP_ID = group[2:0];
        logic [7:0] slot_data [0:7];
        logic       read_group;

        assign write_group[group] = output_fire && (byte_count[5:3] == GROUP_ID);
        assign write_slot[group] = byte_count[2:0] == GROUP_ID;
        assign read_slot[group] = copy_index[2:0] == GROUP_ID;
        assign read_group = (state == COPY_BYTES) && (copy_index[5:3] == GROUP_ID);

        for (genvar slot = 0; slot < 8; slot++) begin : gen_slot
            localparam int ENTRY = 8 * group + slot;

            always_ff @(posedge clk) begin
                if (write_group[group] && write_slot[slot])
                    history[ENTRY] <= m_data;
            end

            assign slot_data[slot] = history[ENTRY] & {8{read_slot[slot]}};
        end

        assign group_data[group] = {8{read_group}} &
                                   (slot_data[0] | slot_data[1] | slot_data[2] | slot_data[3] |
                                    slot_data[4] | slot_data[5] | slot_data[6] | slot_data[7]);
    end

    assign copy_byte = group_data[0] | group_data[1] | group_data[2] | group_data[3] |
                       group_data[4] | group_data[5] | group_data[6] | group_data[7];

    always_ff @(posedge clk) begin
        if (input_fire && state == OPCODE && !s_last && s_data[7:6] != 2'b11) begin
            if (s_data[7:6] == 2'b00)
                remaining_minus_one <= {1'b0, s_data[5:0]};
            else
                remaining_minus_one <= {1'b0, s_data[5:0]} + 7'd2;
        end else if (output_fire && remaining_minus_one != 7'd0) begin
            remaining_minus_one <= remaining_minus_one - 7'd1;
        end

        if (input_fire && state == DISTANCE)
            copy_index <= byte_count[5:0] - s_data[5:0];
        else if (output_fire && state == COPY_BYTES)
            copy_index <= copy_index + 6'd1;

        if (input_fire && state == REPEAT_ARG)
            repeat_byte <= s_data;

        if (input_fire && (state == DISTANCE || state == REPEAT_ARG))
            operand_last <= s_last;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state       <= OPCODE;
            byte_count  <= 11'd0;
            done_status <= STATUS_OK;
        end else begin
            if (output_fire)
                byte_count <= byte_count + 11'd1;
            else if (done_valid && done_ready)
                byte_count <= 11'd0;

            case (state)
                OPCODE: begin
                    if (input_fire) begin
                        if (s_data[7:6] == 2'b11) begin
                            if (s_data == 8'hC0 && s_last)
                                done_status <= STATUS_OK;
                            else
                                done_status <= STATUS_FORMAT;
                            state <= s_last ? REPORT : DRAIN;
                        end else if (s_last) begin
                            done_status <= STATUS_SHORT;
                            state <= REPORT;
                        end else begin
                            case (s_data[7:6])
                                2'b00: state <= LITERAL;
                                2'b01: state <= DISTANCE;
                                2'b10: state <= REPEAT_ARG;
                                default: state <= OPCODE;
                            endcase
                        end
                    end
                end

                LITERAL: begin
                    if (input_fire) begin
                        if (at_limit) begin
                            done_status <= STATUS_LIMIT;
                            state <= s_last ? REPORT : DRAIN;
                        end else if (s_last) begin
                            done_status <= STATUS_SHORT;
                            state <= REPORT;
                        end else if (remaining_minus_one == 7'd0) begin
                            state <= OPCODE;
                        end
                    end
                end

                DISTANCE, REPEAT_ARG: begin
                    if (input_fire) begin
                        if (state == DISTANCE && bad_distance) begin
                            done_status <= STATUS_FORMAT;
                            state <= s_last ? REPORT : DRAIN;
                        end else if (at_limit) begin
                            done_status <= STATUS_LIMIT;
                            state <= s_last ? REPORT : DRAIN;
                        end else begin
                            state <= (state == DISTANCE) ? COPY_BYTES : REPEAT_BYTES;
                        end
                    end
                end

                COPY_BYTES, REPEAT_BYTES: begin
                    // Reaching the limit in this state means another byte is due.
                    if (at_limit) begin
                        done_status <= STATUS_LIMIT;
                        state <= operand_last ? REPORT : DRAIN;
                    end else if (output_fire && remaining_minus_one == 7'd0) begin
                        if (operand_last) begin
                            done_status <= STATUS_SHORT;
                            state <= REPORT;
                        end else begin
                            state <= OPCODE;
                        end
                    end
                end

                DRAIN: begin
                    if (input_fire && s_last)
                        state <= REPORT;
                end

                REPORT: begin
                    if (done_ready)
                        state <= OPCODE;
                end

                default: state <= OPCODE;
            endcase
        end
    end
endmodule
