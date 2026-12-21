module transactional_store (
    input logic clk, rst_n,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [2:0] cmd_op,
    input logic [7:0] cmd_tag,
    input logic [3:0] cmd_dst, cmd_src, cmd_arg,
    input logic [7:0] cmd_data, cmd_mask, cmd_expect,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic [7:0] rsp_tag, rsp_data,
    output logic [2:0] rsp_status,
    output logic [1:0] rsp_depth,
    output logic [15:0] rsp_dirty
);
    localparam logic [2:0] OP_READ   = 3'd0;
    localparam logic [2:0] OP_WRITE  = 3'd1;
    localparam logic [2:0] OP_CAS    = 3'd2;
    localparam logic [2:0] OP_COPY   = 3'd3;
    localparam logic [2:0] OP_BEGIN  = 3'd4;
    localparam logic [2:0] OP_COMMIT = 3'd5;
    localparam logic [2:0] OP_ABORT  = 3'd6;

    localparam logic [2:0] ST_OK       = 3'd0;
    localparam logic [2:0] ST_RESERVED = 3'd1;
    localparam logic [2:0] ST_DEPTH    = 3'd2;
    localparam logic [2:0] ST_LENGTH   = 3'd3;
    localparam logic [2:0] ST_COMPARE  = 3'd4;
    localparam logic [2:0] ST_QUOTA    = 3'd5;

    logic [7:0] current [0:15];
    logic [7:0] snapshot0 [0:15];
    logic [7:0] snapshot1 [0:15];
    logic [7:0] snapshot2 [0:15];
    logic [1:0] depth, next_depth, ancestor_depth;
    logic [15:0] dirty, next_dirty, snapshot_dirty1, snapshot_dirty2;
    logic [15:0] parent_dirty, write_set, candidate_dirty;
    logic [2:0] status;
    logic accept, begin_take, abort_take, write_take;
    logic read_op, single_write_op, copy_op, write_op, commit_op, abort_op;
    logic has_mask, arg_out_of_range;
    logic parent1_select, parent2_select;
    logic history_access, snapshot0_select, snapshot1_select, snapshot2_select;
    logic push0, push1, push2;
    logic [15:0] dst_select;
    logic [7:0] history_value [0:15];
    logic [7:0] old_dst, history_dst, result_data;
    logic return_history, return_old;

    logic [2:0] copy_shift;
    logic [7:0] copy_rot [0:3][0:7];
    logic [7:0] write_payload [0:7];
    logic [7:0] single_payload, copy_mask, keep_mask;

    logic [1:0] pair_count [0:7];
    logic [2:0] nibble_count [0:3];
    logic [3:0] half_count [0:1];
    logic [4:0] union_count;

    assign cmd_ready = rst_n && (!rsp_valid || rsp_ready);
    assign accept = cmd_valid && cmd_ready;

    assign read_op = cmd_op == OP_READ;
    assign single_write_op = (cmd_op == OP_WRITE) || (cmd_op == OP_CAS);
    assign copy_op = cmd_op == OP_COPY;
    assign write_op = single_write_op || copy_op;
    assign commit_op = cmd_op == OP_COMMIT;
    assign abort_op = cmd_op == OP_ABORT;
    assign has_mask = |cmd_mask;
    assign ancestor_depth = depth - cmd_arg[1:0];
    assign arg_out_of_range = cmd_arg > {2'b00, depth};

    assign begin_take = accept && (status == ST_OK) && (cmd_op == OP_BEGIN);
    assign abort_take = accept && (status == ST_OK) && abort_op;
    assign write_take = accept && (status == ST_OK) && write_op;
    assign push0 = begin_take && (depth == 2'd0);
    assign push1 = begin_take && (depth == 2'd1);
    assign push2 = begin_take && (depth == 2'd2);

    assign history_access = (read_op || abort_op) && (cmd_arg != 4'd0);
    assign snapshot0_select = history_access && (ancestor_depth == 2'd0);
    assign snapshot1_select = history_access && (ancestor_depth == 2'd1);
    assign snapshot2_select = history_access && (ancestor_depth == 2'd2);

    assign parent1_select = (commit_op && (depth == 2'd2)) ||
                            (abort_op && (ancestor_depth == 2'd1));
    assign parent2_select = (commit_op && (depth == 2'd3)) ||
                            (abort_op && (ancestor_depth == 2'd2));
    assign parent_dirty = (snapshot_dirty1 & {16{parent1_select}}) |
                          (snapshot_dirty2 & {16{parent2_select}});
    assign candidate_dirty = dirty | parent_dirty | write_set;

    // A copy spans at most eight addresses, so each pair eight bytes apart
    // shares one source lane. Choose the source half before rotating lanes.
    assign copy_shift = cmd_src[2:0] - cmd_dst[2:0];
    assign copy_mask = cmd_mask & {8{copy_op}};
    assign single_payload = cmd_data & cmd_mask & {8{single_write_op}};
    assign keep_mask = ~cmd_mask & {8{!abort_op}};

    for (genvar lane = 0; lane < 8; lane = lane + 1) begin : g_copy_lane
        localparam logic [2:0] LOW_ADDR = 3'(lane);
        logic [2:0] dst_offset;
        logic src_upper, dst_upper, copy_hit;
        logic single_low_hit, single_high_hit;

        assign src_upper = cmd_src[3] ^ (LOW_ADDR < cmd_src[2:0]);
        assign dst_upper = cmd_dst[3] ^ (LOW_ADDR < cmd_dst[2:0]);
        assign dst_offset = LOW_ADDR - cmd_dst[2:0];
        assign copy_hit = copy_op && ({1'b0, dst_offset} < cmd_arg);
        assign single_low_hit = single_write_op && dst_select[lane];
        assign single_high_hit = single_write_op && dst_select[lane + 8];
        assign write_set[lane] = has_mask && (single_low_hit || (copy_hit && !dst_upper));
        assign write_set[lane + 8] = has_mask && (single_high_hit || (copy_hit && dst_upper));

        assign copy_rot[0][lane] = src_upper ? current[lane + 8] : current[lane];
        for (genvar stage = 0; stage < 3; stage = stage + 1) begin : g_rotate
            localparam integer ROTATED_LANE = (lane + (1 << stage)) % 8;
            assign copy_rot[stage + 1][lane] = copy_shift[stage]
                ? copy_rot[stage][ROTATED_LANE] : copy_rot[stage][lane];
        end
        assign write_payload[lane] = (copy_rot[3][lane] & copy_mask) | single_payload;
    end

    for (genvar pair_index = 0; pair_index < 8; pair_index = pair_index + 1) begin : g_count_pair
        assign pair_count[pair_index] = {1'b0, candidate_dirty[2 * pair_index]} +
                                        {1'b0, candidate_dirty[2 * pair_index + 1]};
    end
    for (genvar nibble_index = 0; nibble_index < 4; nibble_index = nibble_index + 1) begin : g_count_nibble
        assign nibble_count[nibble_index] = {1'b0, pair_count[2 * nibble_index]} +
                                            {1'b0, pair_count[2 * nibble_index + 1]};
    end
    for (genvar half_index = 0; half_index < 2; half_index = half_index + 1) begin : g_count_half
        assign half_count[half_index] = {1'b0, nibble_count[2 * half_index]} +
                                        {1'b0, nibble_count[2 * half_index + 1]};
    end
    assign union_count = {1'b0, half_count[0]} + {1'b0, half_count[1]};

    always_comb begin
        status = ST_OK;
        case (cmd_op)
            OP_READ:   if (arg_out_of_range) status = ST_DEPTH;
            OP_WRITE:  status = ST_OK;
            OP_CAS:    if (|((old_dst ^ cmd_expect) & cmd_mask)) status = ST_COMPARE;
            OP_COPY:   if ((cmd_arg == 4'd0) || (cmd_arg > 4'd8)) status = ST_LENGTH;
            OP_BEGIN:  if (depth == 2'd3) status = ST_DEPTH;
            OP_COMMIT: if (depth == 2'd0) status = ST_DEPTH;
            OP_ABORT:  if ((cmd_arg == 4'd0) || arg_out_of_range) status = ST_DEPTH;
            default:   status = ST_RESERVED;
        endcase
        if ((status == ST_OK) && (union_count > 5'd8) &&
            ((write_op && (depth != 2'd0)) || (commit_op && (depth >= 2'd2)))) begin
            status = ST_QUOTA;
        end
    end

    always_comb begin
        next_depth = depth;
        next_dirty = dirty;
        if (status == ST_OK) begin
            case (cmd_op)
                OP_BEGIN: begin
                    next_depth = depth + 2'd1;
                    next_dirty = 16'b0;
                end
                OP_COMMIT: begin
                    next_depth = depth - 2'd1;
                    next_dirty = (depth == 2'd1) ? 16'b0 : candidate_dirty;
                end
                OP_ABORT: begin
                    next_depth = ancestor_depth;
                    next_dirty = parent_dirty;
                end
                OP_WRITE, OP_CAS, OP_COPY: begin
                    if (depth != 2'd0) next_dirty = candidate_dirty;
                end
                default: begin
                end
            endcase
        end
    end

    for (genvar addr = 0; addr < 16; addr = addr + 1) begin : g_byte
        localparam logic [3:0] ADDRESS = 4'(addr);
        localparam integer LANE = addr % 8;

        assign dst_select[addr] = cmd_dst == ADDRESS;
        assign history_value[addr] = (snapshot0[addr] & {8{snapshot0_select}}) |
                                     (snapshot1[addr] & {8{snapshot1_select}}) |
                                     (snapshot2[addr] & {8{snapshot2_select}});

        // A successful BEGIN initializes the entire frozen parent bank
        // before a legal history read or abort can select it.
        always_ff @(posedge clk) begin
            if (push0) snapshot0[addr] <= current[addr];
            if (push1) snapshot1[addr] <= current[addr];
            if (push2) snapshot2[addr] <= current[addr];
        end

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                current[addr] <= 8'b0;
            end else if (abort_take || (write_take && write_set[addr])) begin
                current[addr] <= (current[addr] & keep_mask) |
                                 write_payload[LANE] | history_value[addr];
            end
        end
    end

    for (genvar bit_index = 0; bit_index < 8; bit_index = bit_index + 1) begin : g_read_bit
        logic [15:0] current_bits, history_bits;
        for (genvar addr = 0; addr < 16; addr = addr + 1) begin : g_read_byte
            assign current_bits[addr] = current[addr][bit_index] & dst_select[addr];
            assign history_bits[addr] = history_value[addr][bit_index] & dst_select[addr];
        end
        assign old_dst[bit_index] = |current_bits;
        assign history_dst[bit_index] = |history_bits;
    end

    assign return_history = (status == ST_OK) && read_op && (cmd_arg != 4'd0);
    assign return_old = (status == ST_COMPARE) ||
                        ((status == ST_OK) && (write_op || (read_op && (cmd_arg == 4'd0))));
    assign result_data = (history_dst & {8{return_history}}) | (old_dst & {8{return_old}});

    always_ff @(posedge clk) begin
        if (push1) snapshot_dirty1 <= dirty;
        if (push2) snapshot_dirty2 <= dirty;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            depth <= 2'b0;
            dirty <= 16'b0;
            rsp_valid <= 1'b0;
        end else begin
            if (accept) begin
                depth <= next_depth;
                dirty <= next_dirty;
            end
            if (cmd_ready) rsp_valid <= cmd_valid;
        end
    end

    always_ff @(posedge clk) begin
        if (accept) begin
            rsp_tag <= cmd_tag;
            rsp_data <= result_data;
            rsp_status <= status;
            rsp_depth <= next_depth;
            rsp_dirty <= next_dirty;
        end
    end
endmodule
