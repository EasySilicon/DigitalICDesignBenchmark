// -----------------------------------------------------------------------------
// T07 - 256-byte direct-mapped write-back / write-allocate data cache
//
//   16 lines x 16 bytes (four little-endian 32-bit words per line)
//   address split : [31:8] tag | [7:4] index | [3:2] word | [1:0] = 0
//
// State (everything is a rising-edge flop, no latches / gated clocks):
//   data_mem  16 x 128   no reset (unobservable while valid == 0)
//   tag_mem   16 x 24    no reset
//   valid_q / dirty_q    16 + 16, asynchronous active-low reset
//   request register     tag/index/word, write flag, wdata, masked strobes
//   st                   3-bit FSM, asynchronous active-low reset
//
// FSM:
//   IDLE 000 : req_ready.  The tag compare is done on the incoming address,
//              so the accept edge goes straight to RESP (hit) or MISS.
//   RESP 001 : rsp_valid (pure state decode).  Byte merge for writes.
//              Back to IDLE on rsp_ready.
//   MISS 111 : store the new tag in tag_mem.  Victim dirty -> swap: the
//              victim tag moves into tag_q, go to WBQ.  Else -> RFQ.
//   WBQ  101 : write victim line back at {tag_q (victim tag), index}
//   WBR  011 : wait for the write response, reload tag_q with the new tag
//   RFQ  100 : read (refill) request at {tag_q (new tag), index}
//   RFR  010 : wait for the refill data, write the line, set valid, clear
//              dirty, go to RESP (write misses merge their bytes there).
// -----------------------------------------------------------------------------
`timescale 1ns/1ps

module direct_mapped_writeback_cache (
    input  wire         clk,
    input  wire         rst_n,

    // CPU side
    input  wire         req_valid,
    output wire         req_ready,
    input  wire [31:0]  req_addr,
    input  wire         req_write,
    input  wire [31:0]  req_wdata,
    input  wire [3:0]   req_wstrb,
    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [31:0]  rsp_rdata,

    // backend line interface
    output wire         mem_req_valid,
    input  wire         mem_req_ready,
    output wire         mem_req_write,
    output wire [31:0]  mem_req_addr,
    output wire [127:0] mem_req_wdata,
    input  wire         mem_rsp_valid,
    output wire         mem_rsp_ready,
    input  wire [127:0] mem_rsp_rdata
);

    localparam [2:0] S_IDLE = 3'b000;
    localparam [2:0] S_RESP = 3'b001;
    localparam [2:0] S_MISS = 3'b111;
    localparam [2:0] S_WBQ  = 3'b101;
    localparam [2:0] S_WBR  = 3'b011;
    localparam [2:0] S_RFQ  = 3'b100;
    localparam [2:0] S_RFR  = 3'b010;

    // ------------------------------------------------------------------ state
    reg  [2:0]    st;
    reg  [15:0]   valid_q;
    reg  [15:0]   dirty_q;

    reg  [23:0]   tag_q;      // latched request
    reg  [3:0]    idx_q;
    reg  [1:0]    off_q;
    reg           wr_q;
    reg  [31:0]   wdata_q;
    reg  [3:0]    wstrb_q;    // already masked with req_write

    reg  [383:0]  tag_mem;    // 16 x 24
    reg  [2047:0] data_mem;   // 16 x 128

    wire st_idle  = (st == S_IDLE);
    wire st_resp  = (st == S_RESP);
    wire st_miss  = (st == S_MISS);
    wire mreq_v   = st[2] & ~st[1];                   // S_WBQ, S_RFQ
    wire mrsp_r   = st[1] & ~st[2];                   // S_WBR, S_RFR
    wire wb_done  = mrsp_r &  st[0] & mem_rsp_valid;  // S_WBR
    wire rf_done  = mrsp_r & ~st[0] & mem_rsp_valid;  // S_RFR

    // ------------------------------------------------------- array read ports
    // Tag / valid are read with the incoming index while idle (lookup at the
    // accept edge) and with the latched index afterwards (tag swap).
    // st[1] is 0 in S_IDLE and 1 in the two states that read the stored tag
    // (S_MISS, S_WBR); the other states do not use tag_rd / valid_rd.
    wire [3:0]   idx_rd   = st[1] ? idx_q : req_addr[7:4];

    // tags padded to 32-bit slots so the read is a plain power-of-two mux
    wire [511:0] tag_pad;
    genvar gt;
    generate
        for (gt = 0; gt < 16; gt = gt + 1) begin : g_tagpad
            assign tag_pad[gt*32 +: 32] = {8'h00, tag_mem[gt*24 +: 24]};
        end
    endgenerate

    wire [23:0]  tag_rd   = tag_pad[{idx_rd, 5'b00000} +: 24];
    wire         valid_rd = valid_q[idx_rd];
    wire [127:0] line_rd  = data_mem[{idx_q, 7'b0000000} +: 128];
    wire         dirty_rd = dirty_q[idx_q];   // dirty implies valid

    // only meaningful (and only used) in S_IDLE
    wire hit_in   = valid_rd & (tag_rd == req_addr[31:8]);

    // ---------------------------------------------------------------- outputs
    // rst_n gates req_ready so that no handshake is visible while in reset.
    assign req_ready     = st_idle & rst_n;
    assign rsp_valid     = st_resp;
    assign rsp_rdata     = wr_q ? 32'h0000_0000 : line_rd[{off_q, 5'b00000} +: 32];

    assign mem_req_valid = mreq_v;
    assign mem_req_write = mreq_v & st[0];
    assign mem_rsp_ready = mrsp_r;
    // tag_q holds the victim tag during write-back and the new tag during
    // refill, so the backend address comes straight from flops.
    assign mem_req_addr  = {tag_q, idx_q, 4'b0000};
    assign mem_req_wdata = line_rd;

    // -------------------------------------------------------------------- FSM
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            st <= S_IDLE;
        end else begin
            case (st)
                S_IDLE:  if (req_valid)     st <= hit_in ? S_RESP : S_MISS;
                S_RESP:  if (rsp_ready)     st <= S_IDLE;
                S_MISS:                     st <= dirty_rd ? S_WBQ : S_RFQ;
                S_WBQ:   if (mem_req_ready) st <= S_WBR;
                S_WBR:   if (mem_rsp_valid) st <= S_RFQ;
                S_RFQ:   if (mem_req_ready) st <= S_RFR;
                S_RFR:   if (mem_rsp_valid) st <= S_RESP;
                default: st <= S_IDLE;
            endcase
        end
    end

    // ------------------------------------------------------- request register
    wire tag_swap = (st_miss & dirty_rd) | wb_done;

    always @(posedge clk) begin
        if (st_idle & req_valid)
            tag_q <= req_addr[31:8];
        else if (tag_swap)
            tag_q <= tag_rd;
    end

    always @(posedge clk) begin
        if (st_idle & req_valid) begin
            idx_q   <= req_addr[7:4];
            off_q   <= req_addr[3:2];
            wr_q    <= req_write;
            wdata_q <= req_wdata;
            wstrb_q <= req_wstrb & {4{req_write}};
        end
    end

    // ---------------------------------------------------- valid / dirty bits
    wire set_dirty = st_resp & (|wstrb_q);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            valid_q <= 16'h0000;
            dirty_q <= 16'h0000;
        end else begin
            if (rf_done) begin
                valid_q[idx_q] <= 1'b1;
                dirty_q[idx_q] <= 1'b0;
            end else if (set_dirty) begin
                dirty_q[idx_q] <= 1'b1;
            end
        end
    end

    // ------------------------------------------------------- tag / data write
    // The new tag is stored in S_MISS.  For a dirty victim the old tag is
    // saved in tag_q at the same edge.  A stale-data line carrying the new tag
    // is never observable: hits are only evaluated in S_IDLE, which is
    // re-entered only after the refill has replaced the data.
    wire          tag_upd = st_miss;

    // Line write data: refill data in S_RFR, replicated CPU word otherwise.
    wire [127:0]  wline   = st[1] ? mem_rsp_rdata : {4{wdata_q}};   // st[1]=0 only matters in S_RESP

    genvar gl, gb;
    generate
        for (gl = 0; gl < 16; gl = gl + 1) begin : g_line
            localparam integer LINE_I = gl;
            localparam [3:0]   LINE   = LINE_I[3:0];
            wire line_sel = (idx_q == LINE);

            always @(posedge clk) begin
                if (line_sel & tag_upd)
                    tag_mem[gl*24 +: 24] <= tag_q;
            end

            for (gb = 0; gb < 16; gb = gb + 1) begin : g_byte
                localparam integer WORD_I = gb / 4;
                localparam [1:0]   WORD   = WORD_I[1:0];
                wire byte_we = rf_done |
                               (st_resp & wstrb_q[gb % 4] & (off_q == WORD));
                always @(posedge clk) begin
                    if (line_sel & byte_we)
                        data_mem[gl*128 + gb*8 +: 8] <= wline[gb*8 +: 8];
                end
            end
        end
    endgenerate

    // req_addr[1:0] is unused: CPU addresses are word aligned.
    wire unused_ok = &{1'b0, req_addr[1:0]};

endmodule
