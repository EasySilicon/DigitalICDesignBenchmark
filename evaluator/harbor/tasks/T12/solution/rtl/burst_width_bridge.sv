module burst_width_bridge (
    input  logic         clk, rst_n,
    input  logic         cmd_valid,
    output logic         cmd_ready,
    input  logic [1:0]   cmd_tag,
    input  logic         cmd_write,
    input  logic [31:0]  cmd_addr,
    input  logic [1:0]   cmd_words_m1,
    input  logic [127:0] cmd_data,
    input  logic [15:0]  cmd_strb,
    output logic         req_valid,
    input  logic         req_ready,
    output logic [1:0]   req_tag, req_index,
    output logic         req_write,
    output logic [31:0]  req_addr,
    output logic [63:0]  req_data,
    output logic [7:0]   req_strb,
    input  logic         rsp_valid,
    output logic         rsp_ready,
    input  logic [1:0]   rsp_tag, rsp_index,
    input  logic [63:0]  rsp_data,
    input  logic         rsp_error,
    output logic         done_valid,
    input  logic         done_ready,
    output logic [1:0]   done_tag,
    output logic [127:0] done_data,
    output logic         done_error
);
    logic [3:0] occupied;
    logic [1:0] tag_order [0:3];
    // The high pointer bit distinguishes an empty queue from a full queue.
    logic [2:0] tail_ptr, issue_ptr, head_ptr;
    logic [1:0] issue_index;

    logic [28:0] base_by_tag [0:3];
    logic        odd_by_tag [0:3];
    logic        write_by_tag [0:3];
    logic [1:0]  length_by_tag [0:3];
    logic [1:0]  remaining_by_tag [0:3];
    logic        error_by_tag [0:3];
    logic [15:0] strobe_by_tag [0:3];
    // Each slot holds either the write payload or the gathered read words.
    logic [127:0] payload_by_tag [0:3];

    logic take_cmd, take_req, take_rsp, take_done;
    logic [2:0] cmd_span, issue_span;
    logic [1:0] cmd_beat_count;

    logic issue_odd;
    logic [1:0] issue_length;
    logic [28:0] issue_beat_addr;
    logic [127:0] issue_payload;
    logic [15:0] issue_strobe;
    logic aligned_first, aligned_second, odd_first, odd_second, odd_third;
    logic [35:0] issue_word0, issue_word1, issue_word2, issue_word3;
    logic [35:0] lower_lane, upper_lane;

    logic rsp_odd;
    logic rsp_first, rsp_second, rsp_third;
    logic [3:0] rsp_word_enable;
    logic [31:0] rsp_low, rsp_high, rsp_even_word, rsp_odd_word;

    logic [1:0] done_length;
    logic [127:0] done_payload;
    logic done_read;

    assign cmd_ready = rst_n && !occupied[cmd_tag];
    assign req_valid = rst_n && (issue_ptr != tail_ptr);
    assign rsp_ready = rst_n;
    assign done_valid = rst_n && (head_ptr != tail_ptr)
                      && (remaining_by_tag[done_tag] == 2'd0);

    assign take_cmd  = cmd_valid  && cmd_ready;
    assign take_req  = req_valid  && req_ready;
    assign take_rsp  = rsp_valid  && rsp_ready;
    assign take_done = done_valid && done_ready;

    // The last covered logical word determines the last aligned beat.
    assign cmd_span = {1'b0, cmd_words_m1} + {2'b00, cmd_addr[2]};
    assign cmd_beat_count = cmd_span[2:1] + 2'd1;
    assign issue_span = {1'b0, issue_length} + {2'b00, issue_odd};

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            tail_ptr    <= 3'd0;
            issue_ptr   <= 3'd0;
            head_ptr    <= 3'd0;
            issue_index <= 2'd0;
        end else begin
            if (take_cmd)
                tail_ptr <= tail_ptr + 3'd1;
            if (take_done)
                head_ptr <= head_ptr + 3'd1;
            if (take_req) begin
                if (issue_index == issue_span[2:1]) begin
                    issue_ptr   <= issue_ptr + 3'd1;
                    issue_index <= 2'd0;
                end else begin
                    issue_index <= issue_index + 2'd1;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (take_cmd)
            tag_order[tail_ptr[1:0]] <= cmd_tag;
    end

    assign req_tag = tag_order[issue_ptr[1:0]];
    assign req_index = issue_index;
    assign req_write = write_by_tag[req_tag];
    assign issue_odd = odd_by_tag[req_tag];
    assign issue_length = length_by_tag[req_tag];
    assign issue_beat_addr = base_by_tag[req_tag] + {27'b0, issue_index};
    assign req_addr = {issue_beat_addr, 3'b000};
    assign issue_payload = payload_by_tag[req_tag];
    assign issue_strobe = strobe_by_tag[req_tag];

    assign aligned_first  = req_write && !issue_odd && (issue_index == 2'd0);
    assign aligned_second = req_write && !issue_odd && (issue_index == 2'd1);
    assign odd_first      = req_write &&  issue_odd && (issue_index == 2'd0);
    assign odd_second     = req_write &&  issue_odd && (issue_index == 2'd1);
    assign odd_third      = req_write &&  issue_odd && (issue_index == 2'd2);

    assign issue_word0 = {issue_strobe[3:0],   issue_payload[31:0]};
    assign issue_word1 = {issue_strobe[7:4],   issue_payload[63:32]};
    assign issue_word2 = {issue_strobe[11:8],  issue_payload[95:64]};
    assign issue_word3 = {issue_strobe[15:12], issue_payload[127:96]};

    assign lower_lane = ({36{aligned_first}}  & issue_word0)
                      | ({36{odd_second}}     & issue_word1)
                      | ({36{aligned_second}} & issue_word2)
                      | ({36{odd_third}}      & issue_word3);
    assign upper_lane = ({36{odd_first}} & issue_word0)
                      | ({36{aligned_first && (issue_length != 2'd0)}} & issue_word1)
                      | ({36{odd_second && issue_length[1]}} & issue_word2)
                      | ({36{aligned_second && (issue_length == 2'd3)}} & issue_word3);
    assign req_data = {upper_lane[31:0], lower_lane[31:0]};
    assign req_strb = {upper_lane[35:32], lower_lane[35:32]};

    assign rsp_odd = odd_by_tag[rsp_tag];
    assign rsp_first  = (rsp_index == 2'd0);
    assign rsp_second = (rsp_index == 2'd1);
    assign rsp_third  = (rsp_index == 2'd2);
    assign rsp_word_enable[0] = rsp_first;
    assign rsp_word_enable[1] = rsp_odd ? rsp_second : rsp_first;
    assign rsp_word_enable[2] = rsp_second;
    assign rsp_word_enable[3] = rsp_odd ? rsp_third : rsp_second;

    assign rsp_low  = rsp_data[31:0]  & {32{!rsp_error}};
    assign rsp_high = rsp_data[63:32] & {32{!rsp_error}};
    assign rsp_even_word = rsp_odd ? rsp_high : rsp_low;
    assign rsp_odd_word  = rsp_odd ? rsp_low  : rsp_high;

    assign done_tag = tag_order[head_ptr[1:0]];
    assign done_error = error_by_tag[done_tag];
    assign done_length = length_by_tag[done_tag];
    assign done_payload = payload_by_tag[done_tag];
    assign done_read = !write_by_tag[done_tag];
    assign done_data[31:0]   = done_payload[31:0]   & {32{done_read}};
    assign done_data[63:32]  = done_payload[63:32]  & {32{done_read && (done_length != 2'd0)}};
    assign done_data[95:64]  = done_payload[95:64]  & {32{done_read && done_length[1]}};
    assign done_data[127:96] = done_payload[127:96] & {32{done_read && (done_length == 2'd3)}};

    for (genvar t = 0; t < 4; t++) begin : g_tag
        localparam logic [1:0] TAG = t;
        logic load_slot, retire_slot, respond_slot;
        logic load_write, gather_read;

        assign load_slot = take_cmd && (cmd_tag == TAG);
        assign retire_slot = take_done && (done_tag == TAG);
        assign respond_slot = take_rsp && (rsp_tag == TAG);
        assign load_write = load_slot && cmd_write;
        assign gather_read = respond_slot && !write_by_tag[t];

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n)
                occupied[t] <= 1'b0;
            else if (load_slot)
                occupied[t] <= 1'b1;
            else if (retire_slot)
                occupied[t] <= 1'b0;
        end

        always_ff @(posedge clk) begin
            if (load_slot) begin
                base_by_tag[t]      <= cmd_addr[31:3];
                odd_by_tag[t]       <= cmd_addr[2];
                write_by_tag[t]     <= cmd_write;
                length_by_tag[t]    <= cmd_words_m1;
                remaining_by_tag[t] <= cmd_beat_count;
                error_by_tag[t]     <= 1'b0;
            end else if (respond_slot) begin
                remaining_by_tag[t] <= remaining_by_tag[t] - 2'd1;
                error_by_tag[t]     <= error_by_tag[t] | rsp_error;
            end
            if (load_write)
                strobe_by_tag[t] <= cmd_strb;
        end

        for (genvar w = 0; w < 4; w++) begin : g_word
            always_ff @(posedge clk) begin
                if (load_write)
                    payload_by_tag[t][32*w +: 32] <= cmd_data[32*w +: 32];
                else if (gather_read && rsp_word_enable[w])
                    payload_by_tag[t][32*w +: 32] <= ((w % 2) == 0) ? rsp_even_word : rsp_odd_word;
            end
        end
    end
endmodule
