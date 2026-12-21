// Single-C-tag RX admission (benchmark feature ticket).
//
// Sits between the raw GMII decoder and the RX frame FIFO.  Every decoded byte
// is forwarded unmodified through one register stage; the only thing this block
// decides is the terminal user bundle {tagged, TCI[15:0], bad}.  A policy
// rejection sets the bad bit on the terminal beat so the existing frame FIFO
// rolls the whole tentative frame back.  No packet buffer lives here.
//
// Added byte-retaining state: 1 pipeline byte + 2 TCI bytes (3 of 32 allowed).
// Configuration snapshot (55 bits), a saturating 5-bit header offset counter and
// a handful of classification flags are control state.
`timescale 1ns/1ps
`default_nettype none
module rx_vlan_admission (
    input wire clk,                         // RX clock.
    input wire rst,                         // Active-high RX reset.
    input wire [7:0] s_data,                 // Decoded body, including padding.
    input wire s_valid,                     // Valid byte; there is no backpressure.
    input wire s_last,                      // Final decoded body byte.
    input wire s_bad,                       // Existing MAC/FCS failure marker.
    input wire cfg_enable,                 // Per-frame admission enable.
    input wire cfg_accept_untagged,         // Admit untagged packets.
    input wire cfg_accept_priority,         // Admit VID=0 independently of list.
    input wire [3:0] cfg_valid,              // Valid bits for the four VID entries.
    input wire [47:0] cfg_vids,              // Entry i occupies [12*i +: 12].
    output wire [7:0] m_data,               // Unmodified body byte.
    output wire m_valid,                    // Unmodified byte validity.
    output wire m_last,                     // Unmodified frame boundary.
    output wire [17:0] m_user,              // {tagged,TCI[15:0],bad}; terminal only.
    output wire vlan_drop                   // RX-domain policy rejection pulse.
);
    // ------------------------------------------------------------------
    // Frame tracking.  off_q is the body offset of the byte currently on the
    // raw interface; it saturates at 18 so a long payload can never be
    // re-parsed as a header.
    // ------------------------------------------------------------------
    reg        in_frame_q;
    reg [4:0]  off_q;

    // Snapshot of every policy input, taken with the first decoded valid byte.
    reg        snap_en_q, snap_untag_q, snap_prio_q;
    reg [3:0]  snap_valid_q;
    reg [47:0] snap_vids_q;

    // Header classification state.
    reg        hi81_q, hi88_q;              // high octet of the field in progress
    reg        ctag_q, stag_q;              // complete outer field classification
    reg        nested_q;                    // complete inner field is 8100/88A8
    reg        vid_ok_q;                    // snapshot admits this TCI's VID
    reg [15:0] tci_q;

    wire first = s_valid & ~in_frame_q;
    // The first byte can also be the last one: use the live pins on that edge.
    wire en = in_frame_q ? snap_en_q : cfg_enable;

    wire lo00 = (s_data == 8'h00);
    wire loA8 = (s_data == 8'hA8);
    wire field_8100 = hi81_q & lo00;        // field completed by the current byte
    wire field_88a8 = hi88_q & loA8;

    wire at13 = (off_q == 5'd13);
    wire at17 = (off_q == 5'd17);
    wire lt13 = (off_q <  5'd13);
    wire lt17 = (off_q <  5'd17);           // only meaningful when !lt13 && !at13

    wire [11:0] vid = tci_q[11:0];
    wire vid_match = (snap_valid_q[0] & (vid == snap_vids_q[11:0]))  |
                     (snap_valid_q[1] & (vid == snap_vids_q[23:12])) |
                     (snap_valid_q[2] & (vid == snap_vids_q[35:24])) |
                     (snap_valid_q[3] & (vid == snap_vids_q[47:36]));
    wire vid_ok_c = (vid == 12'h000) ? snap_prio_q :
                    (vid == 12'hFFF) ? 1'b0 : vid_match;

    // Decision for a frame whose terminal byte is the current byte.
    wire nested_now = at17 ? (field_8100 | field_88a8) : nested_q;
    reg  deny;
    always @* begin
        if (lt13)
            deny = 1'b1;                                    // header incomplete
        else if (at13)
            deny = field_88a8 | field_8100 | ~snap_untag_q; // tag w/o TCI, or flag
        else if (stag_q)
            deny = 1'b1;
        else if (ctag_q)
            deny = lt17 | nested_now | ~vid_ok_q;           // truncated/nested/VID
        else
            deny = ~snap_untag_q;
    end

    wire term     = s_valid & s_last;
    wire reject   = en & deny;
    wire tagged_c = en & ctag_q & ~lt13 & ~at13 & ~deny;

    // Output register stage (data, boundary and terminal bundle move together).
    // tci_q is only rewritten at body offsets 14/15 of a later frame, so it is
    // still this frame's TCI while the registered terminal beat is presented;
    // gating it with the registered tagged flag gives terminal-only metadata.
    reg [7:0]  m_data_q;
    reg        m_valid_q, m_last_q, m_bad_q, m_tagged_q, drop_q;

    assign m_data    = m_data_q;
    assign m_valid   = m_valid_q;
    assign m_last    = m_last_q;
    assign m_user    = {m_tagged_q, tci_q & {16{m_tagged_q}}, m_bad_q};
    assign vlan_drop = drop_q;

    // Control state: explicit asynchronous reset in the RX domain.
    always @(posedge clk or posedge rst) begin
        if (rst) begin
            in_frame_q <= 1'b0;
            off_q      <= 5'd0;
            m_valid_q  <= 1'b0;
            m_last_q   <= 1'b0;
            m_bad_q    <= 1'b0;
            m_tagged_q <= 1'b0;
            drop_q     <= 1'b0;
        end else begin
            m_valid_q  <= s_valid;
            m_last_q   <= term;
            m_bad_q    <= s_valid & (s_bad | (s_last & reject));
            m_tagged_q <= term & tagged_c;
            drop_q     <= term & reject & ~s_bad;
            if (s_valid) begin
                in_frame_q <= ~s_last;
                if (s_last)
                    off_q <= 5'd0;
                else if (off_q != 5'd18)
                    off_q <= off_q + 5'd1;
            end
        end
    end

    // Payload/classification registers are only observable through the
    // reset control state above; they are still reset for a clean epoch.
    always @(posedge clk or posedge rst) begin
        if (rst) begin
            snap_en_q    <= 1'b0;
            snap_untag_q <= 1'b0;
            snap_prio_q  <= 1'b0;
            snap_valid_q <= 4'd0;
            snap_vids_q  <= 48'd0;
            hi81_q       <= 1'b0;
            hi88_q       <= 1'b0;
            ctag_q       <= 1'b0;
            stag_q       <= 1'b0;
            nested_q     <= 1'b0;
            vid_ok_q     <= 1'b0;
            tci_q        <= 16'd0;
            m_data_q     <= 8'd0;
        end else begin
            m_data_q <= s_data;
            if (first) begin
                snap_en_q    <= cfg_enable;
                snap_untag_q <= cfg_accept_untagged;
                snap_prio_q  <= cfg_accept_priority;
                snap_valid_q <= cfg_valid;
                snap_vids_q  <= cfg_vids;
            end
            if (s_valid) begin
                case (off_q)
                    5'd12, 5'd16: begin
                        hi81_q <= (s_data == 8'h81);
                        hi88_q <= (s_data == 8'h88);
                    end
                    5'd13: begin
                        ctag_q <= field_8100;
                        stag_q <= field_88a8;
                    end
                    5'd14: tci_q[15:8] <= s_data;
                    5'd15: tci_q[7:0]  <= s_data;
                    5'd17: nested_q <= field_8100 | field_88a8;
                    default: ;
                endcase
                if (off_q == 5'd16)
                    vid_ok_q <= vid_ok_c;
            end
        end
    end
endmodule
`default_nettype wire
