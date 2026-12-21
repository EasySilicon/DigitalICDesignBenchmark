`default_nettype none
module dma_2d (
    input  logic         clk, rst_n,
    input  logic         cmd_valid,
    output logic         cmd_ready,
    input  logic         cmd_queue,
    input  logic [7:0]   cmd_tag,
    input  logic [31:0]  cmd_src, cmd_dst,
    input  logic [7:0]   cmd_src_stride, cmd_dst_stride,
    input  logic [3:0]   cmd_rows,
    input  logic [7:0]   cmd_row_bytes,
    output logic         rd_valid,
    input  logic         rd_ready,
    output logic [1:0]   rd_id, rd_len_m1,
    output logic [31:0]  rd_addr,
    input  logic         rr_valid,
    output logic         rr_ready,
    input  logic [1:0]   rr_id,
    input  logic [127:0] rr_data,
    input  logic         rr_last, rr_error,
    output logic         wr_valid,
    input  logic         wr_ready,
    output logic [1:0]   wr_id, wr_len_m1,
    output logic [31:0]  wr_addr,
    output logic [511:0] wr_data,
    output logic [63:0]  wr_strb,
    input  logic         wb_valid,
    output logic         wb_ready,
    input  logic [1:0]   wb_id,
    input  logic         wb_error,
    output logic         done_valid,
    input  logic         done_ready,
    output logic         done_queue,
    output logic [7:0]   done_tag,
    output logic [1:0]   done_status,
    output logic [2:0]   done_fail_row,
    output logic [10:0]  done_bytes
);
    typedef enum logic [2:0] {
        EMPTY, READ_REQUEST, READ_RESPONSE,
        WRITE_BUILD, WRITE_RESPONSE, COMPLETE
    } slot_state_t;
    typedef enum logic [1:0] {FRAME_EMPTY, FRAME_SEND} frame_state_t;

    // Two circular slots per queue. A slot is also a read and write ID.
    slot_state_t slot_state_q [0:3];
    logic [1:0] head_q, tail_q;
    logic [7:0] tag_q [0:3];
    logic [31:0] src_q [0:3], dst_q [0:3];
    logic [7:0] src_stride_q [0:3], dst_stride_q [0:3], row_bytes_q [0:3];
    logic [3:0] total_rows_q [0:3];
    logic [2:0] row_q [0:3];
    logic [10:0] committed_q [0:3];
    logic [1:0] status_q [0:3];

    logic [3:0] read_cursor_q [0:3], write_cursor_q [0:3];
    logic [1:0] response_beat_q [0:3];
    logic read_error_q [0:3];
    logic [2:0] active_read_beats_q [0:3], active_write_beats_q [0:3];
    logic [6:0] active_write_bytes_q [0:3];

    // Every word used for writing is filled by a successful read in the
    // current row. Stale and uninitialized bits can only reach masked lanes.
    logic [127:0] row_data_q [0:3][0:7];

    logic read_valid_q, completion_valid_q;
    logic [1:0] read_owner_q, completion_owner_q;
    logic [1:0] read_priority_q, write_priority_q;
    logic completion_priority_q;
    frame_state_t frame_state_q;
    logic [1:0] frame_owner_q;
    logic [2:0] frame_beats_q;
    logic [31:0] frame_addr_q;
    logic [63:0] burst_mask;
    logic [6:0] burst_bytes;

    logic [1:0] command_slot;
    logic read_found, write_found, completion_found;
    logic [1:0] next_reader, next_writer, next_completion;
    logic [31:0] write_base;
    logic [2:0] read_beats;

    function automatic logic [3:0] words_for_row(
        input logic [3:0] offset, input logic [7:0] byte_count
    );
        return 4'((8'(offset) + byte_count + 8'd15) >> 4);
    endfunction

    function automatic logic [31:0] beat_address(
        input logic [27:0] aligned_word, input logic [3:0] cursor
    );
        return {aligned_word, 4'b0} + {24'b0, cursor, 4'b0};
    endfunction

    function automatic logic [2:0] burst_beats(
        input logic [3:0] offset, input logic [7:0] size,
        input logic [3:0] cursor, input logic [7:0] page_word
    );
        logic [3:0] row_remaining;
        logic [8:0] page_remaining;
        logic [2:0] limit;
        row_remaining = words_for_row(offset, size) - cursor;
        page_remaining = 9'd256 - {1'b0, page_word};
        limit = row_remaining >= 4 ? 3'd4 : row_remaining[2:0];
        return page_remaining < {6'b0, limit} ? page_remaining[2:0] : limit;
    endfunction

    assign command_slot = {cmd_queue, tail_q[cmd_queue]};
    assign cmd_ready = rst_n && slot_state_q[command_slot] == EMPTY;

    assign rd_valid = rst_n && read_valid_q;
    assign rd_id = read_owner_q;
    assign rd_addr = beat_address(src_q[read_owner_q][31:4], read_cursor_q[read_owner_q]);
    assign read_beats = burst_beats(
        src_q[read_owner_q][3:0], row_bytes_q[read_owner_q], read_cursor_q[read_owner_q], rd_addr[11:4]
    );
    assign rd_len_m1 = read_beats[1:0] - 2'd1;
    assign rr_ready = rst_n && slot_state_q[rr_id] == READ_RESPONSE;

    assign write_base = beat_address(dst_q[next_writer][31:4], write_cursor_q[next_writer]);
    assign wr_valid = rst_n && frame_state_q == FRAME_SEND;
    assign wr_id = frame_owner_q;
    assign wr_addr = frame_addr_q;
    assign wr_len_m1 = frame_beats_q[1:0] - 2'd1;
    // Register only burst metadata. While blocked, ownership protects
    // the entire row buffer and the source and destination offsets.
    assign wr_strb = burst_mask;
    assign wb_ready = rst_n && slot_state_q[wb_id] == WRITE_RESPONSE;

    assign done_valid = rst_n && completion_valid_q;
    assign done_queue = completion_owner_q[1];
    assign done_tag = tag_q[completion_owner_q];
    assign done_status = status_q[completion_owner_q];
    assign done_fail_row = done_status == 0 ? 3'b0 : row_q[completion_owner_q];
    assign done_bytes = committed_q[completion_owner_q];

    always_comb begin
        read_found = 1'b0;
        write_found = 1'b0;
        next_reader = '0;
        next_writer = '0;
        for (int offset = 0; offset < 4; offset++) begin
            if (!read_found && (!read_valid_q || read_owner_q != read_priority_q + 2'(offset)) && slot_state_q[read_priority_q + 2'(offset)] == READ_REQUEST) begin
                next_reader = read_priority_q + 2'(offset);
                read_found = 1'b1;
            end
            if (!write_found && (frame_state_q != FRAME_SEND || frame_owner_q != write_priority_q + 2'(offset)) && slot_state_q[write_priority_q + 2'(offset)] == WRITE_BUILD) begin
                next_writer = write_priority_q + 2'(offset);
                write_found = 1'b1;
            end
        end

        next_completion = {completion_priority_q, head_q[completion_priority_q]};
        if (slot_state_q[next_completion] != COMPLETE)
            next_completion = {~completion_priority_q, head_q[~completion_priority_q]};
        completion_found = slot_state_q[next_completion] == COMPLETE;
    end

    logic [7:0] start_byte, end_byte, burst_byte;
    logic [7:0] lo, hi;
    always_comb begin
        for (int k=0;k<4;k++)
            wr_data[128*k+:128] = row_data_q[frame_owner_q][write_cursor_q[frame_owner_q][2:0]+3'(k)];
        start_byte = {4'b0,dst_q[frame_owner_q][3:0]};
        end_byte = start_byte + row_bytes_q[frame_owner_q];
        burst_byte = {write_cursor_q[frame_owner_q],4'b0};
        lo = burst_byte == 0 ? start_byte : 0;
        hi = end_byte - burst_byte;
        if (hi > {1'b0,frame_beats_q,4'b0}) hi = {1'b0,frame_beats_q,4'b0};
        for (int lane=0;lane<64;lane++)
            burst_mask[lane] = 8'(lane)>=lo && 8'(lane)<hi;
        burst_bytes = hi[6:0] - lo[6:0];
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            head_q <= '0;
            tail_q <= '0;
            read_valid_q <= 1'b0;
            completion_valid_q <= 1'b0;
            read_owner_q <= '0;
            completion_owner_q <= '0;
            read_priority_q <= '0;
            write_priority_q <= '0;
            completion_priority_q <= 1'b0;
            frame_state_q <= FRAME_EMPTY;
            frame_owner_q <= '0;
            frame_beats_q <= '0;
            frame_addr_q <= '0;
            for (int slot = 0; slot < 4; slot++) begin
                slot_state_q[slot] <= EMPTY;
                tag_q[slot] <= '0;
                src_q[slot] <= '0;
                dst_q[slot] <= '0;
                src_stride_q[slot] <= '0;
                dst_stride_q[slot] <= '0;
                row_bytes_q[slot] <= '0;
                total_rows_q[slot] <= '0;
                row_q[slot] <= '0;
                committed_q[slot] <= '0;
                status_q[slot] <= '0;
                read_cursor_q[slot] <= '0;
                write_cursor_q[slot] <= '0;
                response_beat_q[slot] <= '0;
                read_error_q[slot] <= 1'b0;
                active_read_beats_q[slot] <= '0;
                active_write_beats_q[slot] <= '0;
                active_write_bytes_q[slot] <= '0;
            end
        end else begin
            if (cmd_valid && cmd_ready) begin
                tail_q[cmd_queue] <= ~tail_q[cmd_queue];
                slot_state_q[command_slot] <= READ_REQUEST;
                tag_q[command_slot] <= cmd_tag;
                src_q[command_slot] <= cmd_src;
                dst_q[command_slot] <= cmd_dst;
                src_stride_q[command_slot] <= cmd_src_stride;
                dst_stride_q[command_slot] <= cmd_dst_stride;
                row_bytes_q[command_slot] <= cmd_row_bytes;
                total_rows_q[command_slot] <= cmd_rows;
                row_q[command_slot] <= '0;
                committed_q[command_slot] <= '0;
                status_q[command_slot] <= '0;
                read_cursor_q[command_slot] <= '0;
                write_cursor_q[command_slot] <= '0;
            end

            if ((!read_valid_q || rd_ready) && read_found) begin
                read_owner_q <= next_reader;
                read_valid_q <= 1'b1;
            end
            if (rd_valid && rd_ready) begin
                read_valid_q <= read_found;
                read_priority_q <= rd_id + 2'd1;
                slot_state_q[rd_id] <= READ_RESPONSE;
                active_read_beats_q[rd_id] <= read_beats;
                response_beat_q[rd_id] <= '0;
                read_error_q[rd_id] <= 1'b0;
            end
            if (rr_valid && rr_ready) begin
                response_beat_q[rr_id] <= response_beat_q[rr_id] + 2'd1;
                read_error_q[rr_id] <= read_error_q[rr_id] || rr_error;
                if (rr_last) begin
                    read_cursor_q[rr_id] <= read_cursor_q[rr_id] + {1'b0, active_read_beats_q[rr_id]};
                    if (read_error_q[rr_id] || rr_error) begin
                        status_q[rr_id] <= 2'd1;
                        slot_state_q[rr_id] <= COMPLETE;
                    end else if (read_cursor_q[rr_id] + {1'b0, active_read_beats_q[rr_id]}
                                 == words_for_row(src_q[rr_id][3:0], row_bytes_q[rr_id])) begin
                        slot_state_q[rr_id] <= WRITE_BUILD;
                    end else begin
                        slot_state_q[rr_id] <= READ_REQUEST;
                    end
                end
            end

            case (frame_state_q)
                FRAME_EMPTY: begin
                    if (write_found) begin
                        frame_owner_q <= next_writer;
                        frame_addr_q <= write_base;
                        frame_beats_q <= burst_beats(
                            dst_q[next_writer][3:0], row_bytes_q[next_writer],
                            write_cursor_q[next_writer], write_base[11:4]
                        );
                        frame_state_q <= FRAME_SEND;
                    end
                end
                FRAME_SEND: begin
                    if (wr_valid && wr_ready) begin
                        active_write_beats_q[wr_id] <= frame_beats_q;
                        active_write_bytes_q[wr_id] <= burst_bytes;
                        slot_state_q[wr_id] <= WRITE_RESPONSE;
                        write_priority_q <= wr_id + 2'd1;
                        frame_state_q <= FRAME_EMPTY;
                        // Prefetch a different descriptor while the current request commits.
                        if (write_found) begin
                            frame_owner_q <= next_writer;
                            frame_addr_q <= write_base;
                            frame_beats_q <= burst_beats(dst_q[next_writer][3:0],
                                row_bytes_q[next_writer],write_cursor_q[next_writer],write_base[11:4]);
                            frame_state_q <= FRAME_SEND;
                        end
                    end
                end
                default: frame_state_q <= FRAME_EMPTY;
            endcase

            if (wb_valid && wb_ready) begin
                if (wb_error) begin
                    status_q[wb_id] <= 2'd2;
                    slot_state_q[wb_id] <= COMPLETE;
                end else begin
                    committed_q[wb_id] <= committed_q[wb_id] + {4'b0, active_write_bytes_q[wb_id]};
                    if (write_cursor_q[wb_id] + {1'b0, active_write_beats_q[wb_id]}
                        == words_for_row(dst_q[wb_id][3:0], row_bytes_q[wb_id])) begin
                        if ({1'b0, row_q[wb_id]} + 4'd1 == total_rows_q[wb_id]) begin
                            slot_state_q[wb_id] <= COMPLETE;
                        end else begin
                            row_q[wb_id] <= row_q[wb_id] + 3'd1;
                            src_q[wb_id] <= src_q[wb_id] + {24'b0, src_stride_q[wb_id]};
                            dst_q[wb_id] <= dst_q[wb_id] + {24'b0, dst_stride_q[wb_id]};
                            read_cursor_q[wb_id] <= '0;
                            write_cursor_q[wb_id] <= '0;
                            slot_state_q[wb_id] <= READ_REQUEST;
                        end
                    end else begin
                        write_cursor_q[wb_id] <= write_cursor_q[wb_id] + {1'b0, active_write_beats_q[wb_id]};
                        slot_state_q[wb_id] <= WRITE_BUILD;
                    end
                end
            end

            if (!completion_valid_q && completion_found) begin
                completion_valid_q <= 1'b1;
                completion_owner_q <= next_completion;
            end
            if (done_valid && done_ready) begin
                completion_valid_q <= 1'b0;
                completion_priority_q <= ~done_queue;
                head_q[done_queue] <= ~head_q[done_queue];
                slot_state_q[completion_owner_q] <= EMPTY;
            end
        end
    end

    // A row fits in 128 bytes. Lane rotation precedes storage, sharing
    // one input rotator for all writers instead of shifting a 512-bit burst.
    wire [3:0] rx_beat = read_cursor_q[rr_id] + {2'b0,response_beat_q[rr_id]};
    wire [3:0] src_skip = src_q[rr_id][3:0];
    wire [3:0] dst_skip = dst_q[rr_id][3:0];
    wire [3:0] rotation = dst_skip - src_skip;
    wire [2:0] first = rx_beat[2:0] - 3'(dst_skip < src_skip);
    wire [255:0] doubled = {rr_data,rr_data};
    wire [127:0] rotated = 128'(doubled >> {4'(0-rotation),3'b0});
    for (genvar lane=0;lane<16;lane++) begin : bank
        wire [3:0] origin = 4'(lane)-rotation;
        wire [2:0] target = first+3'(4'(lane)<rotation);
        wire [7:0] offset = {rx_beat,origin}-{4'b0,src_skip};
        always_ff @(posedge clk)
            if (rr_valid && rr_ready && offset < row_bytes_q[rr_id])
                row_data_q[rr_id][target][lane*8+:8] <= rotated[lane*8+:8];
    end
endmodule
`default_nettype wire
