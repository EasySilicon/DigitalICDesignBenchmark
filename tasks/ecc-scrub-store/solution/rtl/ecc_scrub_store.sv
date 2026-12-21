module ecc_scrub_store (
    input  logic        clk, rst_n,
    input  logic [1:0]  req_valid,
    output logic [1:0]  req_ready,
    input  logic [3:0]  req_op,
    input  logic [11:0] req_addr,
    input  logic [63:0] req_wdata,
    input  logic [77:0] req_flip,
    input  logic [15:0] req_tag,
    output logic [1:0]  rsp_valid,
    input  logic [1:0]  rsp_ready,
    output logic [3:0]  rsp_status,
    output logic [63:0] rsp_rdata,
    output logic [15:0] rsp_tag,
    input  logic        scrub_enable,
    output logic        scrub_step,
    output logic [5:0]  scrub_addr,
    output logic [1:0]  scrub_status
);
    localparam logic [1:0] OP_READ   = 2'd0;
    localparam logic [1:0] OP_WRITE  = 2'd1;
    localparam logic [1:0] OP_INJECT = 2'd2;
    localparam logic [1:0] OP_BAD    = 2'd3;

    function automatic logic [37:0] hamming_mask(input integer check_bit);
        for (integer position = 1; position <= 38; position = position + 1) begin
            hamming_mask[position-1] = ((position & (1 << check_bit)) != 0);
        end
    endfunction

    function automatic integer data_position(input integer data_bit);
        integer index;
        index = 0;
        data_position = 0;
        for (integer position = 1; position <= 38; position = position + 1) begin
            if ((position & (position - 1)) != 0) begin
                if (index == data_bit)
                    data_position = position;
                index = index + 1;
            end
        end
    endfunction

    logic [1:0] eligible;
    logic [1:0] op_read, op_write, op_inject;
    logic [1:0] grant [0:1];
    logic [1:0] bank_scrub;
    logic [1:0] bank_status [0:1];
    logic [31:0] bank_rdata [0:1];

    assign eligible = req_valid & (~rsp_valid | rsp_ready) & {2{rst_n}};
    assign req_ready = grant[0] | grant[1];
    assign scrub_step = |bank_scrub;
    assign scrub_status = scrub_addr[0] ? bank_status[1] : bank_status[0];

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            scrub_addr <= 6'd0;
        else if (scrub_step)
            scrub_addr <= scrub_addr + 6'd1;
    end

    for (genvar port = 0; port < 2; port = port + 1) begin : g_port
        logic [1:0] operation;
        logic request_bank;
        logic accepted;
        logic valid_q;
        logic [1:0] status_q;
        logic [31:0] data_q;
        logic [7:0] tag_q;

        assign operation = req_op[2*port +: 2];
        assign request_bank = req_addr[6*port];
        assign op_read[port] = (operation == OP_READ);
        assign op_write[port] = (operation == OP_WRITE);
        assign op_inject[port] = (operation == OP_INJECT);
        assign accepted = req_valid[port] && req_ready[port];

        assign rsp_valid[port] = rst_n && valid_q;
        assign rsp_status[2*port +: 2] = status_q;
        assign rsp_rdata[32*port +: 32] = data_q;
        assign rsp_tag[8*port +: 8] = tag_q;

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n)
                valid_q <= 1'b0;
            else if (accepted)
                valid_q <= 1'b1;
            else if (rsp_ready[port])
                valid_q <= 1'b0;
        end

        // A newly accepted request can replace a response transferred on this edge.
        always_ff @(posedge clk) begin
            if (accepted) begin
                tag_q <= req_tag[8*port +: 8];
                data_q <= request_bank ? bank_rdata[1] : bank_rdata[0];
                case (operation)
                    OP_READ: status_q <= request_bank ? bank_status[1] : bank_status[0];
                    OP_BAD:  status_q <= 2'd3;
                    default: status_q <= 2'd0;
                endcase
            end
        end
    end

    for (genvar bank = 0; bank < 2; bank = bank + 1) begin : g_bank
        localparam logic BANK_ID = (bank == 1);

        logic prefer_port1;
        logic [1:0] candidate;
        logic [1:0] write_grant, inject_grant;
        logic front_read, front_write, front_inject;
        logic [4:0] row_addr;
        logic read_active, write_active;
        logic [31:0] selected_row, live_row;
        logic [38:0] mem [0:31];
        logic [38:0] stored_word, selected_word;
        logic [38:0] flip_mask, flip_delta;
        logic [31:0] write_data, repair_mask, result_data;
        logic [5:0] syndrome;
        logic overall, syndrome_in_range, correctable, uncorrectable;
        logic repair_data;

        assign candidate[0] = eligible[0] && (req_addr[0] == BANK_ID);
        assign candidate[1] = eligible[1] && (req_addr[6] == BANK_ID);
        assign grant[bank][0] = candidate[0] && (!candidate[1] || !prefer_port1);
        assign grant[bank][1] = candidate[1] && (!candidate[0] ||  prefer_port1);

        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n)
                prefer_port1 <= 1'b0;
            else if (|grant[bank])
                prefer_port1 <= grant[bank][0];
        end

        assign bank_scrub[bank] = rst_n && scrub_enable &&
                                  (scrub_addr[0] == BANK_ID) && !(|grant[bank]);
        assign row_addr = ({5{grant[bank][0]}} & req_addr[5:1]) |
                          ({5{grant[bank][1]}} & req_addr[11:7]) |
                          ({5{bank_scrub[bank]}} & scrub_addr[5:1]);

        assign front_read = |(grant[bank] & op_read);
        assign write_grant = grant[bank] & op_write;
        assign inject_grant = grant[bank] & op_inject;
        assign front_write = |write_grant;
        assign front_inject = |inject_grant;
        assign read_active = front_read || front_inject || bank_scrub[bank];
        assign write_active = front_write || front_inject ||
                              (bank_scrub[bank] && correctable);

        assign write_data = ({32{write_grant[0]}} & req_wdata[31:0]) |
                            ({32{write_grant[1]}} & req_wdata[63:32]);
        assign flip_mask = ({39{inject_grant[0]}} & req_flip[38:0]) |
                           ({39{inject_grant[1]}} & req_flip[77:39]);

        // Store {overall parity, syndrome, systematic data}. This is an
        // invertible linear representation of the raw 39-bit codeword.
        // A fresh write has zero checks. An injection XORs the transformed
        // mask. Correcting a Hamming or overall parity bit clears all checks.
        assign flip_delta[38] = ^flip_mask;
        for (genvar check = 0; check < 6; check = check + 1) begin : g_check
            localparam logic [37:0] MASK = hamming_mask(check);
            assign flip_delta[32+check] = ^(flip_mask[37:0] & MASK);
        end

        assign syndrome = selected_word[37:32];
        assign overall = selected_word[38];
        assign syndrome_in_range = (syndrome <= 6'd38);
        assign correctable = overall && syndrome_in_range;
        assign uncorrectable = (|syndrome) && (!overall || !syndrome_in_range);
        assign bank_status[bank] = {uncorrectable, correctable};

        assign repair_data = overall && !front_inject;
        for (genvar d = 0; d < 32; d = d + 1) begin : g_data
            localparam logic [5:0] POSITION = 6'(data_position(d));
            assign flip_delta[d] = flip_mask[POSITION-1];
            assign repair_mask[d] = repair_data && (syndrome == POSITION);
        end

        // The read array returns zero on a plain write. The same XOR path
        // serves reads, raw injections and scrub repairs.
        assign result_data = selected_word[31:0] ^ (flip_delta[31:0] | repair_mask);
        assign stored_word[31:0] = result_data | write_data;
        assign stored_word[38:32] = {7{front_inject}} &
                                    (selected_word[38:32] ^ flip_delta[38:32]);
        assign bank_rdata[bank] = {32{front_read && !uncorrectable}} & result_data;

        // Only the row-valid bits require reset. Invalid rows contribute zero
        // to the read mux, including when the first operation is an injection.
        for (genvar row = 0; row < 32; row = row + 1) begin : g_row
            localparam logic [4:0] ROW = 5'(row);
            logic initialized;

            assign selected_row[row] = (row_addr == ROW);
            assign live_row[row] = selected_row[row] && read_active && initialized;

            always_ff @(posedge clk or negedge rst_n) begin
                if (!rst_n)
                    initialized <= 1'b0;
                else if (selected_row[row] && (front_write || front_inject))
                    initialized <= 1'b1;
            end

            always_ff @(posedge clk) begin
                if (selected_row[row] && write_active)
                    mem[row] <= stored_word;
            end
        end

        for (genvar column = 0; column < 39; column = column + 1) begin : g_column
            logic [31:0] selected_bits;
            for (genvar row = 0; row < 32; row = row + 1) begin : g_mux_input
                assign selected_bits[row] = live_row[row] & mem[row][column];
            end
            assign selected_word[column] = |selected_bits;
        end
    end
endmodule
