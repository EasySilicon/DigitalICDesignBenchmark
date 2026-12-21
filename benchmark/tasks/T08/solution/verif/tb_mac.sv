// Self-checking verification environment for mac_1g_repair (task T08).
//
// Independent of DUT internals: only the 39 frozen ports are used.  The
// scoreboards are byte-exact models built from the stimulus:
//   * TX: every accepted AXI beat is recorded; each GMII burst is compared
//     against preamble/SFD/body/zero-pad/FCS computed with a bit-serial CRC.
//   * RX: every frame put on the GMII wire is classified by a software model
//     of the VLAN admission policy using the configuration visible at the raw
//     decoder's first-byte edge; delivered bytes, boundaries and terminal
//     metadata are compared beat by beat, presented-but-stalled beats included.
//   * rx_vlan_drop pulses are counted and position-checked in the RX domain.
//
// Select a scenario with +TEST=<name>; +SEED, +LOGIC_HALF_NS, +RX_PHASE_NS and
// +TX_PHASE_NS select the stimulus seed and the clock profile.
`timescale 1ns/1ps
module tb_mac;
    typedef byte unsigned bq_t[$];

    // ------------------------------------------------------------------
    // Clocks, resets, DUT
    // ------------------------------------------------------------------
    real logic_half_ns = 5.0, rx_phase_ns = 1.3, tx_phase_ns = 0.6;
    logic logic_clk = 0, tx_clk = 0, rx_clk = 0;
    initial begin
        void'($value$plusargs("LOGIC_HALF_NS=%f", logic_half_ns));
        if (logic_half_ns < 3.125 || logic_half_ns > 6.25) $fatal(1, "logic clock outside 80..160 MHz");
        forever #(logic_half_ns) logic_clk = ~logic_clk;
    end
    initial begin
        void'($value$plusargs("TX_PHASE_NS=%f", tx_phase_ns));
        #(tx_phase_ns + 0.001); forever #4 tx_clk = ~tx_clk;
    end
    initial begin
        void'($value$plusargs("RX_PHASE_NS=%f", rx_phase_ns));
        #(rx_phase_ns + 0.002); forever #4 rx_clk = ~rx_clk;
    end

    logic logic_rst = 1, tx_rst = 1, rx_rst = 1;
    logic [7:0] tx_axis_tdata = 0, rx_axis_tdata, gmii_rxd = 0, gmii_txd;
    logic tx_axis_tvalid = 0, tx_axis_tlast = 0, tx_axis_tuser = 0, tx_axis_tready;
    logic rx_axis_tvalid, rx_axis_tlast, rx_axis_tuser, rx_axis_tready = 0;
    logic rx_axis_tagged; logic [15:0] rx_axis_tci;
    logic gmii_rx_dv = 0, gmii_rx_er = 0, gmii_tx_en, gmii_tx_er;
    logic cfg_vlan_enable = 0, cfg_accept_untagged = 1, cfg_accept_priority = 0;
    logic [3:0] cfg_vlan_valid = 0; logic [47:0] cfg_vlan_vids = 0;
    logic rx_vlan_drop;
    logic tx_error_underflow, rx_error_bad_frame, rx_error_bad_fcs;
    logic tx_fifo_overflow, tx_fifo_bad_frame, tx_fifo_good_frame;
    logic rx_fifo_overflow, rx_fifo_bad_frame, rx_fifo_good_frame;

    mac_1g_repair dut (.*);

    // ------------------------------------------------------------------
    // Bookkeeping
    // ------------------------------------------------------------------
    int seed = 1;
    string cur_test = "none";
    int errors = 0;
    function automatic void err(input string msg);
        errors++;
        if (errors <= 40) $display("ERROR t=%0t [%s seed=%0d] %s", $time, cur_test, seed, msg);
    endfunction

    // Three independent xorshift streams keep stimulus deterministic no matter
    // how concurrent driver processes interleave.
    int unsigned s_rx = 1, s_tx = 2, s_rdy = 3;
    function automatic int unsigned rnd_rx();
        s_rx ^= s_rx << 13; s_rx ^= s_rx >> 17; s_rx ^= s_rx << 5; return s_rx;
    endfunction
    function automatic int unsigned rnd_tx();
        s_tx ^= s_tx << 13; s_tx ^= s_tx >> 17; s_tx ^= s_tx << 5; return s_tx;
    endfunction
    function automatic int unsigned rnd_rdy();
        s_rdy ^= s_rdy << 13; s_rdy ^= s_rdy >> 17; s_rdy ^= s_rdy << 5; return s_rdy;
    endfunction

    // Bit-serial CRC exactly as written in the specification (section 6.5).
    function automatic logic [31:0] crc_byte(input logic [31:0] old, input byte unsigned datum);
        logic [31:0] c; logic fb;
        c = old;
        for (int b = 0; b < 8; b++) begin
            fb = c[0] ^ datum[b];
            c = c >> 1;
            if (fb) c = c ^ 32'hEDB88320;
        end
        return c;
    endfunction
    function automatic logic [31:0] crc_of(input bq_t d, input int pad);
        logic [31:0] c;
        c = 32'hFFFFFFFF;
        foreach (d[i]) c = crc_byte(c, d[i]);
        for (int i = 0; i < pad; i++) c = crc_byte(c, 8'h00);
        return ~c;
    endfunction
    function automatic bq_t pat(input int n);
        bq_t b;
        for (int i = 0; i < n; i++) b.push_back(8'((17 * i + 3) & 255));
        return b;
    endfunction

    // ------------------------------------------------------------------
    // TX scoreboard: accepted input beats -> expected wire frames
    // ------------------------------------------------------------------
    bq_t tx_part, txq_body, wire_bytes;
    int txq_len[$];
    int exp_tx_good = 0, exp_tx_bad = 0, tx_frames_seen = 0, tx_bytes_seen = 0;
    int n_tx_gf = 0, n_tx_bf = 0, n_tx_of = 0, n_tx_under = 0;
    bit saw_tx_stall = 0;
    int last_tx_len = -1;                      // previous frame's submitted length

    always @(posedge logic_clk) begin
        if (!logic_rst) begin
            if (tx_axis_tvalid && !tx_axis_tready) saw_tx_stall = 1;
            if (tx_axis_tvalid && tx_axis_tready) begin
                tx_part.push_back(tx_axis_tdata);
                if (tx_axis_tlast) begin
                    if (!tx_axis_tuser) begin
                        txq_len.push_back(tx_part.size());
                        foreach (tx_part[i]) txq_body.push_back(tx_part[i]);
                        exp_tx_good++;
                    end else exp_tx_bad++;
                    tx_part.delete();
                end
            end
            if (tx_fifo_good_frame) n_tx_gf++;
            if (tx_fifo_bad_frame) n_tx_bf++;
            if (tx_fifo_overflow) n_tx_of++;
            if (tx_error_underflow) n_tx_under++;
        end
    end

    function automatic void check_tx_burst();
        int L, W, n, bad_off; bq_t e; logic [31:0] fcs; byte unsigned x;
        n = wire_bytes.size();
        if (txq_len.size() == 0) begin
            err($sformatf("TX: unexpected wire burst of %0d octets (no committed good frame outstanding)", n));
            return;
        end
        L = txq_len.pop_front();
        for (int i = 0; i < L; i++) e.push_back(txq_body.pop_front());
        W = (L < 60) ? 60 : L;
        if (n != W + 12)
            err($sformatf("TX frame %0d: LENGTH input L=%0d expects %0d enabled octets (body %0d), got %0d (prev L=%0d)",
                          tx_frames_seen, L, W + 12, W, n, last_tx_len));
        for (int i = 0; i < 7 && i < n; i++)
            if (wire_bytes[i] != 8'h55) begin
                err($sformatf("TX frame %0d: PREAMBLE octet %0d = %02x", tx_frames_seen, i, wire_bytes[i])); break;
            end
        if (n > 7 && wire_bytes[7] != 8'hD5) err($sformatf("TX frame %0d: SFD = %02x", tx_frames_seen, wire_bytes[7]));
        bad_off = -1;
        for (int i = 0; i < W && 8 + i < n; i++) begin
            x = (i < L) ? e[i] : 8'h00;
            if (wire_bytes[8 + i] != x) begin bad_off = i; break; end
        end
        if (bad_off >= 0)
            err($sformatf("TX frame %0d: %s mismatch at body offset %0d: wire %02x expected %02x (L=%0d, prev L=%0d)",
                          tx_frames_seen, bad_off < L ? "BODY" : "PADDING", bad_off, wire_bytes[8 + bad_off],
                          bad_off < L ? e[bad_off] : 8'h00, L, last_tx_len));
        fcs = crc_of(e, W - L);
        if (n >= W + 12) begin
            if ({wire_bytes[8 + W + 3], wire_bytes[8 + W + 2], wire_bytes[8 + W + 1], wire_bytes[8 + W]} != fcs)
                err($sformatf("TX frame %0d: FCS mismatch: wire %02x %02x %02x %02x expected %02x %02x %02x %02x (L=%0d, prev L=%0d)",
                              tx_frames_seen, wire_bytes[8 + W], wire_bytes[8 + W + 1], wire_bytes[8 + W + 2], wire_bytes[8 + W + 3],
                              fcs[7:0], fcs[15:8], fcs[23:16], fcs[31:24], L, last_tx_len));
        end
        last_tx_len = L;
        tx_frames_seen++;
        tx_bytes_seen += L;
    endfunction

    bit prev_tx_en = 0; int tx_idle = 100000; int min_ifg_seen = 100000;
    always @(posedge tx_clk) begin
        if (tx_rst) begin
            prev_tx_en = 0; tx_idle = 100000; wire_bytes.delete();
        end else begin
            if (gmii_tx_er) err("TX: gmii_tx_er asserted");
            if (gmii_tx_en) begin
                if (!prev_tx_en) begin
                    if (tx_idle < 12) err($sformatf("TX: IFG too short: %0d idle samples", tx_idle));
                    if (tx_idle < min_ifg_seen) min_ifg_seen = tx_idle;
                end
                wire_bytes.push_back(gmii_txd);
            end else begin
                if (prev_tx_en) begin check_tx_burst(); wire_bytes.delete(); tx_idle = 0; end
                if (tx_idle < 100000) tx_idle++;
            end
            prev_tx_en = gmii_tx_en;
        end
    end

    // ------------------------------------------------------------------
    // RX scoreboard: expected delivered byte stream with terminal metadata
    // ------------------------------------------------------------------
    bq_t rxq_data;
    bit rxq_last[$];
    logic [16:0] rxq_meta[$];                  // {tagged, tci}; zero on non-terminal
    int rxq_fid[$];
    int rxf_len[$];
    int rx_fid = 0;
    bit lenient = 0;                           // overflow tests: frames may be skipped whole
    int rx_skipped = 0;
    int exp_rx_frames = 0, exp_drops = 0, exp_badfcs = 0, exp_badframe = 0;
    int rx_frames_seen = 0, rx_bytes_seen = 0, drops = 0;
    int n_rx_gf = 0, n_rx_bf = 0, n_rx_of = 0, n_badfcs = 0, n_badframe = 0;
    bit prev_stall = 0; logic [26:0] prev_bundle; bit rx_sof = 1; int max_term_stall = 0, cur_stall = 0;
    bit leak_flag = 0;

    function automatic void rx_skip_frame();
        int l;
        l = rxf_len.pop_front();
        for (int i = 0; i < l; i++) begin
            void'(rxq_data.pop_front()); void'(rxq_last.pop_front());
            void'(rxq_meta.pop_front()); void'(rxq_fid.pop_front());
        end
        rx_skipped++;
    endfunction

    always @(posedge logic_clk) begin
        logic [26:0] bundle; byte unsigned ed; bit el; logic [16:0] em; int ef;
        if (logic_rst) begin
            prev_stall = 0; rx_sof = 1; leak_flag = 0; cur_stall = 0;
        end else begin
            bundle = {rx_axis_tdata, rx_axis_tlast, rx_axis_tuser, rx_axis_tagged, rx_axis_tci};
            if (prev_stall) begin
                if (!rx_axis_tvalid) err("RX: tvalid withdrawn during backpressure");
                else if (bundle !== prev_bundle)
                    err($sformatf("RX: stalled bundle changed {data,last,user,tagged,tci}: %07x -> %07x", prev_bundle, bundle));
            end
            if (rx_axis_tvalid) begin
                if (lenient && rx_sof && !prev_stall) begin
                    // whole frames lost to capacity overflow may be absent
                    while (rxf_len.size() > 0 && rxq_data[0] != rx_axis_tdata) rx_skip_frame();
                end
                if (rxq_data.size() == 0) begin
                    if (!leak_flag)
                        err($sformatf("RX: valid output with no committed good frame expected (data %02x last %b) - prefix leak or duplicate",
                                      rx_axis_tdata, rx_axis_tlast));
                    leak_flag = 1;
                end else if (!prev_stall) begin
                    // check every presented beat, accepted or not
                    ed = rxq_data[0]; el = rxq_last[0]; em = rxq_meta[0]; ef = rxq_fid[0];
                    if (rx_axis_tdata !== ed)
                        err($sformatf("RX frame %0d: BODY mismatch got %02x expected %02x (last got %b exp %b)", ef, rx_axis_tdata, ed, rx_axis_tlast, el));
                    else if (rx_axis_tlast !== el)
                        err($sformatf("RX frame %0d: BOUNDARY mismatch tlast got %b expected %b", ef, rx_axis_tlast, el));
                    if (rx_axis_tuser !== 1'b0) err($sformatf("RX frame %0d: tuser set on delivered beat", ef));
                    if ({rx_axis_tagged, rx_axis_tci} !== em)
                        err($sformatf("RX frame %0d: METADATA mismatch last=%b got tagged=%b tci=%04x expected tagged=%b tci=%04x",
                                      ef, rx_axis_tlast, rx_axis_tagged, rx_axis_tci, em[16], em[15:0]));
                end
                if (rx_axis_tready) begin
                    rx_bytes_seen++;
                    if (rxq_data.size() > 0) begin
                        void'(rxq_data.pop_front()); el = rxq_last.pop_front();
                        void'(rxq_meta.pop_front()); void'(rxq_fid.pop_front());
                        if (el) void'(rxf_len.pop_front());
                    end
                    if (rx_axis_tlast) rx_frames_seen++;
                    rx_sof = rx_axis_tlast;
                    cur_stall = 0;
                end else begin
                    if (rx_axis_tlast) begin cur_stall++; if (cur_stall > max_term_stall) max_term_stall = cur_stall; end
                end
            end else leak_flag = 0;
            prev_stall = rx_axis_tvalid && !rx_axis_tready;
            prev_bundle = bundle;
            if (rx_fifo_good_frame) n_rx_gf++;
            if (rx_fifo_bad_frame) n_rx_bf++;
            if (rx_fifo_overflow) n_rx_of++;
            if (rx_error_bad_fcs) n_badfcs++;
            if (rx_error_bad_frame) n_badframe++;
        end
    end

    // VLAN-drop pulse monitor (RX domain).  since_fall==0 is the sample that
    // coincides with the raw terminal byte; a fixed delay of up to 2 is legal.
    bit dv_prev = 0; int since_fall = 1000; bit drop_seen = 0;
    always @(posedge rx_clk) begin
        if (rx_rst) begin dv_prev = 0; since_fall = 1000; drop_seen = 0; end
        else begin
            if (rx_vlan_drop) begin
                drops++;
                if (since_fall > 2) err($sformatf("rx_vlan_drop sampled outside terminal window (offset %0d)", since_fall));
                if (drop_seen) err("rx_vlan_drop high for more than one sample for one frame");
                drop_seen = 1;
            end
            if (dv_prev && !gmii_rx_dv) begin since_fall = 0; drop_seen = 0; end
            else if (since_fall < 1000) since_fall++;
            dv_prev = gmii_rx_dv;
        end
    end

    // ------------------------------------------------------------------
    // Independent VLAN admission model
    // ------------------------------------------------------------------
    localparam int P_BYPASS = 0, P_UNTAG = 1, P_TAG = 2, P_DENY = 3;
    function automatic logic [54:0] cfg_now();
        return {cfg_vlan_enable, cfg_accept_untagged, cfg_accept_priority, cfg_vlan_valid, cfg_vlan_vids};
    endfunction
    function automatic logic [54:0] mkcfg(input bit en, untag, prio, input logic [3:0] mask, input logic [47:0] vids);
        return {en, untag, prio, mask, vids};
    endfunction
    function automatic logic [47:0] vids4(input int a, b, c, d);
        return {12'(d), 12'(c), 12'(b), 12'(a)};
    endfunction
    function automatic int policy(input bq_t b, input logic [54:0] c);
        bit en, untag, prio; logic [3:0] mask; logic [47:0] vids; int L;
        logic [15:0] outer, tci, inner; logic [11:0] vid;
        {en, untag, prio, mask, vids} = c;
        L = b.size();
        if (!en) return P_BYPASS;
        if (L < 14) return P_DENY;
        outer = {b[12], b[13]};
        if (outer == 16'h88A8) return P_DENY;
        if (outer != 16'h8100) return untag ? P_UNTAG : P_DENY;
        if (L < 18) return P_DENY;
        tci = {b[14], b[15]}; inner = {b[16], b[17]};
        if (inner == 16'h8100 || inner == 16'h88A8) return P_DENY;
        vid = tci[11:0];
        if (vid == 12'hFFF) return P_DENY;
        if (vid == 12'h000) return prio ? P_TAG : P_DENY;
        for (int i = 0; i < 4; i++)
            if (mask[i] && vids[12 * i +: 12] == vid) return P_TAG;
        return P_DENY;
    endfunction

    // ------------------------------------------------------------------
    // Drivers
    // ------------------------------------------------------------------
    task automatic set_cfg(input logic [54:0] c);
        @(negedge rx_clk);
        {cfg_vlan_enable, cfg_accept_untagged, cfg_accept_priority, cfg_vlan_valid, cfg_vlan_vids} = c;
    endtask

    // Raw GMII frame.  corrupt: 0 none, 1 flip FCS bit <er_off>, 2 rx_er on
    // body offset <er_off>, 3 rx_er on FCS octet <er_off>.  The configuration
    // pins change to upd_cfg on the edge that samples wire octet upd_off
    // (octets counted from the first body byte, continuing through FCS/idle).
    // stop_after >= 0 abandons the burst after that many body octets (reset tests).
    task automatic send_rx_wire(input bq_t body, input int corrupt, input int er_off, input int ifg,
                                input int upd_off, input logic [54:0] upd_cfg, input int stop_after);
        logic [31:0] fcs; int n;
        n = body.size();
        fcs = crc_of(body, 0);
        if (corrupt == 1) fcs = fcs ^ (32'h1 << (er_off & 31));
        for (int i = 0; i < 8; i++) begin
            @(negedge rx_clk); gmii_rx_dv = 1; gmii_rx_er = 0; gmii_rxd = (i == 7) ? 8'hD5 : 8'h55;
        end
        for (int k = 0; k < n + 4 + ifg; k++) begin
            if (stop_after >= 0 && k == stop_after) return;
            @(negedge rx_clk);
            if (k == upd_off)
                {cfg_vlan_enable, cfg_accept_untagged, cfg_accept_priority, cfg_vlan_valid, cfg_vlan_vids} = upd_cfg;
            if (k < n) begin
                gmii_rxd = body[k]; gmii_rx_er = (corrupt == 2 && k == er_off);
            end else if (k < n + 4) begin
                gmii_rxd = 8'(fcs >> (8 * (k - n))); gmii_rx_er = (corrupt == 3 && (k - n) == er_off);
            end else begin
                gmii_rx_dv = 0; gmii_rxd = 0; gmii_rx_er = 0;
            end
        end
    endtask

    bit pace = 0;
    // Classify with the snapshot the DUT must take (pins as sampled on the edge
    // of the raw decoder's first valid byte = the edge sampling wire octet 6),
    // record expectations, then drive the wire.
    task automatic rx_frame(input bq_t body, input int corrupt = 0, input int er_off = 22, input int ifg = 12,
                            input int upd_off = -1, input logic [54:0] upd_cfg = 0);
        logic [54:0] snap; int pol; bit raw_bad;
        if (pace) while (rxq_data.size() + body.size() > 2600) @(negedge rx_clk);
        snap = (upd_off >= 0 && upd_off <= 6) ? upd_cfg : cfg_now();
        pol = policy(body, snap);
        raw_bad = (corrupt != 0);
        if (pol == P_DENY && !raw_bad) exp_drops++;
        if (corrupt == 1) exp_badfcs++;
        if (raw_bad) exp_badframe++;
        if (!raw_bad && pol != P_DENY) begin
            foreach (body[i]) begin
                rxq_data.push_back(body[i]);
                rxq_last.push_back(i == body.size() - 1);
                rxq_meta.push_back((i == body.size() - 1 && pol == P_TAG) ? {1'b1, body[14], body[15]} : 17'd0);
                rxq_fid.push_back(rx_fid);
            end
            rxf_len.push_back(body.size());
            exp_rx_frames++;
        end
        rx_fid++;
        send_rx_wire(body, corrupt, er_off, ifg, upd_off, upd_cfg, -1);
    endtask

    function automatic bq_t mk(input int len, input logic [15:0] outer, input logic [15:0] tci = 0,
                               input logic [15:0] inner = 16'h0800, input int salt = 0);
        bq_t b;
        for (int i = 0; i < len; i++) b.push_back(8'((17 * i + 3 + salt * 29) & 255));
        if (len > 12) b[12] = outer[15:8];
        if (len > 13) b[13] = outer[7:0];
        if (outer == 16'h8100) begin
            if (len > 14) b[14] = tci[15:8];
            if (len > 15) b[15] = tci[7:0];
            if (len > 16) b[16] = inner[15:8];
            if (len > 17) b[17] = inner[7:0];
        end
        return b;
    endfunction

    // TX stream driver.  gap: 0 none (back to back), 1 three cycles after every
    // 7th byte, 2 random, 3 seventeen cycles before the terminal beat.
    task automatic send_tx(input bq_t body, input bit bad = 0, input int gap = 0);
        int n, g; bit acc;
        n = body.size();
        for (int i = 0; i < n; i++) begin
            g = 0;
            if (gap == 3 && i == n - 1) g = 17;
            if (gap == 2 && (rnd_tx() % 4) == 0) g = 1 + rnd_tx() % 5;
            if (g > 0) begin
                tx_axis_tvalid = 0; tx_axis_tlast = 0; tx_axis_tuser = 0;
                repeat (g) @(negedge logic_clk);
            end
            tx_axis_tvalid = 1; tx_axis_tdata = body[i];
            tx_axis_tlast = (i == n - 1); tx_axis_tuser = bad && (i == n - 1);
            do begin acc = tx_axis_tready; @(negedge logic_clk); end while (!acc);
            if (gap == 1 && i % 7 == 6) begin
                tx_axis_tvalid = 0; tx_axis_tlast = 0; tx_axis_tuser = 0;
                repeat (3) @(negedge logic_clk);
            end
        end
        tx_axis_tvalid = 0; tx_axis_tlast = 0; tx_axis_tuser = 0;
    endtask

    // RX sink.  rdy_mode: 0 hold low, 1 always ready, 2 random (rdy_pct %),
    // 3 periodic 5-of-7.  term_stall forces that many stall cycles on every
    // presented terminal beat.
    int rdy_mode = 0, rdy_pct = 70, term_stall = 0, ts_cnt = 0, rdy_k = 0;
    always @(negedge logic_clk) begin
        bit r;
        rdy_k++;
        case (rdy_mode)
            0: r = 0;
            1: r = 1;
            2: r = (rnd_rdy() % 100) < rdy_pct;
            default: r = (rdy_k % 7 != 0 && rdy_k % 7 != 1);
        endcase
        if (term_stall > 0 && rx_axis_tvalid && rx_axis_tlast) begin
            if (ts_cnt < term_stall) begin r = 0; ts_cnt++; end
            else if (r) ts_cnt = 0;
        end
        rx_axis_tready = r;
    end

    task automatic clear_scoreboards();
        tx_part.delete(); txq_body.delete(); txq_len.delete(); wire_bytes.delete();
        rxq_data.delete(); rxq_last.delete(); rxq_meta.delete(); rxq_fid.delete(); rxf_len.delete();
        exp_tx_good = 0; exp_tx_bad = 0; tx_frames_seen = 0; tx_bytes_seen = 0;
        n_tx_gf = 0; n_tx_bf = 0; n_tx_of = 0; n_tx_under = 0;
        exp_rx_frames = 0; exp_drops = 0; exp_badfcs = 0; exp_badframe = 0;
        rx_frames_seen = 0; rx_bytes_seen = 0; drops = 0; rx_skipped = 0;
        n_rx_gf = 0; n_rx_bf = 0; n_rx_of = 0; n_badfcs = 0; n_badframe = 0;
        last_tx_len = -1; ts_cnt = 0;
    endtask

    // Coordinated asynchronous reset: asserted off any clock edge, held for well
    // over eight cycles of the slowest clock, released per domain on that
    // domain's falling edge in a selectable order, followed by settling.
    task automatic do_reset(input int order = 0);
        #(1.37);
        logic_rst = 1; tx_rst = 1; rx_rst = 1;
        tx_axis_tvalid = 0; tx_axis_tlast = 0; tx_axis_tuser = 0;
        gmii_rx_dv = 0; gmii_rx_er = 0; gmii_rxd = 0;
        clear_scoreboards();                    // new traffic epoch
        repeat (12) @(negedge logic_clk);
        repeat (12) @(negedge rx_clk);
        case (order % 4)
            0: begin @(negedge logic_clk); logic_rst = 0; @(negedge tx_clk); tx_rst = 0; @(negedge rx_clk); rx_rst = 0; end
            1: begin @(negedge rx_clk); rx_rst = 0; repeat (3) @(negedge tx_clk); tx_rst = 0; repeat (5) @(negedge logic_clk); logic_rst = 0; end
            2: begin @(negedge tx_clk); tx_rst = 0; @(negedge rx_clk); rx_rst = 0; @(negedge logic_clk); logic_rst = 0; end
            default: begin @(negedge rx_clk); rx_rst = 0; repeat (4) @(negedge logic_clk); logic_rst = 0; repeat (2) @(negedge tx_clk); tx_rst = 0; end
        endcase
        repeat (40) @(negedge logic_clk);
        repeat (40) @(negedge rx_clk);
        clear_scoreboards();
        @(negedge logic_clk);
    endtask

    task automatic wait_rx(input int settle = 80);
        int t;
        t = 0;
        while (rxq_data.size() > 0 && t < 600000) begin @(negedge logic_clk); t++; end
        if (rxq_data.size() > 0) err($sformatf("RX: drain timeout, %0d expected bytes never delivered", rxq_data.size()));
        repeat (settle) @(negedge logic_clk);
    endtask
    task automatic wait_tx(input int settle = 40);
        int t;
        t = 0;
        while ((txq_len.size() > 0 || gmii_tx_en) && t < 600000) begin @(negedge tx_clk); t++; end
        if (txq_len.size() > 0) err($sformatf("TX: timeout, %0d committed good frames never reached the wire", txq_len.size()));
        repeat (settle) @(negedge tx_clk);
    endtask

    // Compare event counters against the stimulus ledger.
    task automatic check_rx(input string what, input bit status = 1);
        if (rx_frames_seen != exp_rx_frames)
            err($sformatf("%s: delivered RX frames %0d expected %0d", what, rx_frames_seen, exp_rx_frames));
        if (drops != exp_drops)
            err($sformatf("%s: rx_vlan_drop samples %0d expected %0d (cfg en=%b untag=%b prio=%b mask=%04b vids=%012x)", what, drops, exp_drops,
                          cfg_vlan_enable, cfg_accept_untagged, cfg_accept_priority, cfg_vlan_valid, cfg_vlan_vids));
        if (status) begin
            if (n_badfcs != exp_badfcs) err($sformatf("%s: rx_error_bad_fcs events %0d expected %0d", what, n_badfcs, exp_badfcs));
            if (n_badframe != exp_badframe) err($sformatf("%s: rx_error_bad_frame events %0d expected %0d", what, n_badframe, exp_badframe));
            if (n_rx_gf != exp_rx_frames) err($sformatf("%s: rx_fifo_good_frame events %0d expected %0d", what, n_rx_gf, exp_rx_frames));
            if (n_rx_of != 0) err($sformatf("%s: unexpected rx_fifo_overflow events %0d", what, n_rx_of));
        end
    endtask
    task automatic check_tx(input string what);
        if (tx_frames_seen != exp_tx_good)
            err($sformatf("%s: TX wire frames %0d expected %0d", what, tx_frames_seen, exp_tx_good));
        if (n_tx_gf != exp_tx_good) err($sformatf("%s: tx_fifo_good_frame events %0d expected %0d", what, n_tx_gf, exp_tx_good));
        if (n_tx_bf != exp_tx_bad) err($sformatf("%s: tx_fifo_bad_frame events %0d expected %0d", what, n_tx_bf, exp_tx_bad));
        if (n_tx_under != 0) err($sformatf("%s: tx_error_underflow events %0d", what, n_tx_under));
        if (n_tx_of != 0) err($sformatf("%s: tx_fifo_overflow events %0d", what, n_tx_of));
    endtask

    // one RX frame, fully checked
    task automatic rx1(input string what, input bq_t body, input int corrupt = 0, input int er_off = 22,
                       input int upd_off = -1, input logic [54:0] upd_cfg = 0);
        rx_frame(body, corrupt, er_off, 12, upd_off, upd_cfg);
        wait_rx(60);
        check_rx(what);
    endtask

    // ------------------------------------------------------------------
    // Scenarios
    // ------------------------------------------------------------------
    localparam logic [47:0] VL = {12'd4094, 12'd333, 12'd22, 12'd7};

    task automatic t_tx_lengths();
        int lens[11] = '{14, 15, 42, 58, 59, 60, 61, 64, 100, 256, 1518};
        logic [31:0] ref_fcs[11] = '{32'h42A3B4C7, 32'h2CD3577C, 32'h49F88F4B, 32'hE6F55CFF, 32'hD263E7AD, 32'h95D128D2,
                                     32'h974862D0, 32'h056ACB21, 32'hE8F3D600, 32'h8C70078C, 32'hD4ED7F1F};
        bq_t b;
        // oracle self-check against the published arithmetic vectors
        b = {8'h31, 8'h32, 8'h33, 8'h34, 8'h35, 8'h36, 8'h37, 8'h38, 8'h39};
        if (crc_of(b, 0) != 32'hCBF43926) err("CRC oracle self-check failed");
        foreach (lens[i])
            if (crc_of(pat(lens[i]), lens[i] < 60 ? 60 - lens[i] : 0) != ref_fcs[i])
                err($sformatf("CRC oracle vector L=%0d mismatch", lens[i]));
        foreach (lens[i]) begin
            @(negedge logic_clk); send_tx(pat(lens[i]), 0, 0); wait_tx(); check_tx($sformatf("isolated L=%0d", lens[i]));
        end
        // all-zero short body, non-zero final payload before one pad byte
        b = {}; for (int i = 0; i < 42; i++) b.push_back(8'h00);
        @(negedge logic_clk); send_tx(b); wait_tx(); check_tx("all-zero 42");
        b = pat(59); b[58] = 8'hFF;
        @(negedge logic_clk); send_tx(b); wait_tx(); check_tx("nonzero final 59");
        b = pat(60); b[59] = 8'h00;
        @(negedge logic_clk); send_tx(b); wait_tx(); check_tx("zero final 60");
        // gaps through the header, gap before the terminal beat, random gaps
        @(negedge logic_clk); send_tx(pat(42), 0, 1); wait_tx(); check_tx("gaps 42");
        @(negedge logic_clk); send_tx(pat(59), 0, 3); wait_tx(); check_tx("gap before terminal 59");
        @(negedge logic_clk); send_tx(pat(300), 0, 2); wait_tx(); check_tx("random gaps 300");
        @(negedge logic_clk); send_tx(pat(1518), 0, 1); wait_tx(); check_tx("gaps 1518");
        // every supported short length and the padding boundary neighbourhood
        for (int l = 14; l <= 70; l++) begin
            b = {}; for (int i = 0; i < l; i++) b.push_back(8'(rnd_tx()));
            @(negedge logic_clk); send_tx(b, 0, (l % 3 == 0) ? 2 : 0);
        end
        wait_tx(); check_tx("length sweep 14..70");
    endtask

    task automatic t_tx_queue();
        bq_t b; int l;
        // identical repeats, long->short, short->long, boundary alternation
        @(negedge logic_clk);
        send_tx(pat(42)); send_tx(pat(42));
        send_tx(pat(100)); send_tx(pat(42));
        send_tx(pat(42)); send_tx(pat(100));
        send_tx(pat(59)); send_tx(pat(60)); send_tx(pat(61)); send_tx(pat(58));
        wait_tx(); check_tx("queued epochs");
        // bad short then good; bad long then good short
        @(negedge logic_clk);
        send_tx(pat(42), 1); send_tx(pat(42));
        send_tx(pat(700), 1); send_tx(pat(14));
        wait_tx(); check_tx("bad then good");
        // G.1 on TX: A and B retained/queued, C discarded, D must survive
        @(negedge logic_clk);
        send_tx(mk(400, 16'h0800, 0, 0, 1)); send_tx(mk(90, 16'h0800, 0, 0, 2));
        send_tx(mk(120, 16'h0800, 0, 0, 3), 1); send_tx(mk(77, 16'h0800, 0, 0, 4));
        send_tx(mk(30, 16'h0800, 0, 0, 5), 1); send_tx(mk(30, 16'h0800, 0, 0, 6), 1); send_tx(mk(31, 16'h0800, 0, 0, 7));
        wait_tx(); check_tx("overlapping good/bad");
        // interleaved good/bad burst with no input idle cycles, random content
        @(negedge logic_clk);
        for (int k = 0; k < 60; k++) begin
            l = 14 + rnd_tx() % 120;
            b = {}; for (int i = 0; i < l; i++) b.push_back(8'(rnd_tx()));
            send_tx(b, (rnd_tx() % 3) == 0, (k % 5 == 0) ? 2 : 0);
        end
        wait_tx(); check_tx("mixed burst");
        // fill the queue until tready stalls (stalled terminal beats included)
        saw_tx_stall = 0;
        @(negedge logic_clk);
        for (int k = 0; k < 8; k++) send_tx(mk(1518, 16'h0800, 0, 0, k));
        for (int k = 0; k < 40; k++) send_tx(mk(60, 16'h0800, 0, 0, k));
        wait_tx(); check_tx("queue fill / stall");
        $display("INFO tx input stall observed=%0d min IFG seen=%0d", saw_tx_stall, min_ifg_seen);
        if (min_ifg_seen < 12) err("minimum IFG below twelve");
    endtask

    task automatic t_rx_basic();
        rdy_mode = 3;
        set_cfg(mkcfg(0, 0, 0, 0, 0));
        rx1("bypass 60", mk(60, 16'h0800));
        rx1("bypass 61", mk(61, 16'h0800));
        rx1("bypass 80", mk(80, 16'h0800));
        rx1("bypass 1518", mk(1518, 16'h0800));
        rx1("bypass 1518 tagged", mk(1518, 16'h8100, 16'hA007));
        rx1("bad fcs", mk(80, 16'h0800), 1, 24);
        rx1("after bad fcs", mk(80, 16'h0800, 0, 0, 1));
        for (int bit_i = 0; bit_i < 32; bit_i += 5) rx1("bad fcs bit", mk(64, 16'h0800), 1, bit_i);
        rx1("gmii error @22", mk(80, 16'h8100, 16'h0007), 2, 22);
        rx1("after gmii error", mk(80, 16'h8100, 16'h0007));
        rx1("gmii error @0", mk(80, 16'h0800), 2, 0);
        rx1("gmii error @3", mk(80, 16'h0800), 2, 3);
        rx1("gmii error @13", mk(80, 16'h0800), 2, 13);
        rx1("gmii error @17", mk(80, 16'h8100, 16'h0007), 2, 17);
        rx1("gmii error @last", mk(80, 16'h0800), 2, 79);
        rx1("gmii error in fcs", mk(80, 16'h0800), 3, 1);
        rx1("recovery", mk(60, 16'h0800, 0, 0, 2));
        // equal repeated bodies, distinct payloads, back to back at minimum IFG
        for (int k = 0; k < 6; k++) rx_frame(mk(60 + k, 16'h0800, 0, 0, k / 2));
        wait_rx(); check_rx("back-to-back");
    endtask

    task automatic t_rx_policy();
        int vid_of[4] = '{7, 22, 333, 4094};
        logic [15:0] outers[6] = '{16'h0800, 16'h0806, 16'h86DD, 16'h002E, 16'h9100, 16'h0081};
        rdy_mode = 3;
        // all sixteen masks x each slot VID x a non-member, plus slot packing
        for (int m = 0; m < 16; m++) begin
            set_cfg(mkcfg(1, 0, 0, 4'(m), VL));
            for (int s = 0; s < 4; s++) rx1($sformatf("mask %04b slot %0d", m, s), mk(80, 16'h8100, 16'(vid_of[s])));
            rx1($sformatf("mask %04b vid 8", m), mk(80, 16'h8100, 16'h0008));
        end
        // every PCP/DEI value is preserved and ignored for matching
        set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
        for (int p = 0; p < 16; p++) rx1($sformatf("pcp/dei %0d", p), mk(64, 16'h8100, {4'(p), 12'd7}));
        rx1("wrong vid with pcp", mk(80, 16'h8100, 16'hA008));
        // untagged in both flag states, several EtherTypes, reversed tag bytes
        foreach (outers[i]) begin
            set_cfg(mkcfg(1, 1, 0, 4'b0001, VL)); rx1("untagged allowed", mk(80, outers[i]));
            set_cfg(mkcfg(1, 0, 0, 4'b1111, VL)); rx1("untagged denied", mk(80, outers[i]));
        end
        // S-tag, nested tags (with otherwise matching VID), unknown inner types
        set_cfg(mkcfg(1, 1, 1, 4'b1111, VL));
        rx1("s-tag", mk(80, 16'h88A8));
        rx1("nested c", mk(80, 16'h8100, 16'h0007, 16'h8100));
        rx1("nested s", mk(80, 16'h8100, 16'h0007, 16'h88A8));
        rx1("inner unknown", mk(80, 16'h8100, 16'h0007, 16'h1234));
        rx1("inner length", mk(80, 16'h8100, 16'h0007, 16'h002E));
        rx1("inner 8101", mk(80, 16'h8100, 16'h0007, 16'h8101));
        rx1("inner 88a9", mk(80, 16'h8100, 16'h0007, 16'h88A9));
        rx1("inner 81a8", mk(80, 16'h8100, 16'h0007, 16'h81A8));
        rx1("inner 8800", mk(80, 16'h8100, 16'h0007, 16'h8800));
        rx1("outer 81a8", mk(80, 16'h81A8));
        rx1("outer 8800", mk(80, 16'h8800));
        // duplicates, invalid matching entries
        set_cfg(mkcfg(1, 0, 0, 4'b1111, vids4(7, 7, 7, 7)));  rx1("dup valid", mk(80, 16'h8100, 16'h0007));
        set_cfg(mkcfg(1, 0, 0, 4'b0000, vids4(7, 7, 7, 7)));  rx1("dup invalid", mk(80, 16'h8100, 16'h0007));
        set_cfg(mkcfg(1, 0, 0, 4'b0100, vids4(7, 7, 7, 7)));  rx1("dup one valid", mk(80, 16'h8100, 16'h0007));
        set_cfg(mkcfg(1, 0, 0, 4'b1110, vids4(7, 22, 333, 4094))); rx1("matching slot invalid", mk(80, 16'h8100, 16'h0007));
        // priority flag independent of the list
        set_cfg(mkcfg(1, 0, 1, 4'b0000, VL));                 rx1("prio empty list", mk(80, 16'h8100, 16'h0000));
        rx1("prio pcp", mk(80, 16'h8100, 16'hE000));
        rx1("prio dei", mk(80, 16'h8100, 16'h1000));
        rx1("prio upper", mk(80, 16'h8100, 16'hF000));
        set_cfg(mkcfg(1, 1, 0, 4'b0001, vids4(0, 22, 333, 4094))); rx1("prio off listed zero", mk(80, 16'h8100, 16'h0000));
        rx1("prio off listed zero pcp", mk(80, 16'h8100, 16'hA000));
        // reserved VID always rejected, lowest/highest ordinary VIDs
        set_cfg(mkcfg(1, 1, 1, 4'b1111, vids4(4095, 4095, 1, 4094)));
        rx1("reserved listed", mk(80, 16'h8100, 16'h0FFF));
        rx1("reserved upper", mk(80, 16'h8100, 16'hFFFF));
        rx1("vid 1", mk(80, 16'h8100, 16'h0001));
        rx1("vid 4094", mk(80, 16'h8100, 16'h0FFE));
        rx1("vid 4094 pcp", mk(80, 16'h8100, 16'hFFFE));
        // bypass is transparent to every structure
        set_cfg(mkcfg(0, 0, 0, 4'b0001, VL));
        rx1("bypass c-tag", mk(80, 16'h8100, 16'h0007));
        rx1("bypass s-tag", mk(80, 16'h88A8));
        rx1("bypass nested", mk(80, 16'h8100, 16'h0007, 16'h8100));
        rx1("bypass reserved", mk(80, 16'h8100, 16'h0FFF));
        rx1("bypass untagged", mk(80, 16'h0800));
        // address / payload look-alikes
        begin
            bq_t b;
            set_cfg(mkcfg(1, 1, 0, 4'b0001, VL));
            b = mk(80, 16'h0800); b[0] = 8'h81; b[1] = 8'h00; b[6] = 8'h88; b[7] = 8'hA8; rx1("address looks like tag", b);
            set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
            b = mk(80, 16'h8100, 16'h0007); b[64] = 8'h81; b[65] = 8'h00; b[66] = 8'h88; b[67] = 8'hA8;
            b[18] = 8'h81; b[19] = 8'h00; b[30] = 8'h88; b[31] = 8'hA8; b[44] = 8'h81; b[45] = 8'h00; rx1("payload looks like tag", b);
            b = mk(1518, 16'h8100, 16'hA007);
            for (int i = 18; i < 1518; i += 2) begin b[i] = (i % 4 == 0) ? 8'h81 : 8'h88; b[i + 1] = (i % 4 == 0) ? 8'h00 : 8'hA8; end
            rx1("long tagged, payload full of tags", b);
            set_cfg(mkcfg(1, 1, 0, 4'b0001, VL));
            rx1("long untagged", mk(1518, 16'h0800));
        end
        // corruption x policy x bypass precedence (no VLAN event on MAC-bad)
        for (int c = 1; c <= 3; c++) begin
            set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
            rx1("corrupt admitted", mk(80, 16'h8100, 16'h0007), c, c == 3 ? 2 : 22);
            rx1("corrupt denied", mk(80, 16'h8100, 16'h0008), c, c == 3 ? 0 : 22);
            rx1("corrupt denied untagged", mk(80, 16'h0800), c, c == 3 ? 3 : 5);
            set_cfg(mkcfg(0, 0, 0, 4'b0001, VL));
            rx1("corrupt bypass", mk(80, 16'h8100, 16'h0007), c, c == 3 ? 1 : 22);
        end
        set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
        rx1("good after all", mk(80, 16'h8100, 16'h0007));
    endtask

    task automatic t_rx_short();
        logic [15:0] outers[3] = '{16'h0800, 16'h8100, 16'h88A8};
        logic [15:0] inners[3] = '{16'h0800, 16'h8100, 16'h88A8};
        rdy_mode = 1;
        // body lengths 1..24 around offsets 13 and 17, enabled and bypass,
        // preceded by a full tagged frame so predecessor state cannot leak in
        for (int en = 0; en < 2; en++)
            for (int u = 0; u < 2; u++)
                foreach (outers[o])
                    foreach (inners[n])
                        for (int l = 1; l <= 24; l++) begin
                            if (outers[o] != 16'h8100 && n != 0) continue;
                            if (l > 20 && l < 24) continue;
                            set_cfg(mkcfg(1'(en), 1'(u), 0, 4'b0001, VL));
                            if (l % 4 == 1) rx_frame(mk(64, 16'h8100, 16'hA007, 16'h0800, l));
                            rx1($sformatf("short L=%0d en=%0d untag=%0d outer=%04x inner=%04x", l, en, u, outers[o], inners[n]),
                                mk(l, outers[o], 16'h0007, inners[n], l));
                        end
        // short + corrupt: MAC error precedence on truncated headers
        set_cfg(mkcfg(1, 1, 0, 4'b0001, VL));
        rx1("short bad fcs", mk(12, 16'h0800), 1, 3);
        rx1("short ctag bad fcs", mk(16, 16'h8100, 16'h0007), 1, 9);
        rx1("short gmii err", mk(17, 16'h8100, 16'h0007), 2, 15);
        rx1("L=18 good after", mk(18, 16'h8100, 16'h0007));
        rx1("L=14 good after", mk(14, 16'h0800));
    endtask

    task automatic t_rx_snapshot();
        int offs[12] = '{0, 3, 5, 6, 7, 8, 10, 12, 13, 15, 17, 20};
        logic [54:0] a, b; bq_t body;
        rdy_mode = 3;
        foreach (offs[i]) begin
            for (int f = 0; f < 10; f++) begin
                // (a) configuration before, (b) after the edit, body under test
                case (f)
                    0: begin a = mkcfg(1, 0, 0, 4'b0001, VL); b = mkcfg(0, 0, 0, 4'b0001, VL); body = mk(80, 16'h8100, 16'h0008); end // enable 1->0
                    1: begin a = mkcfg(0, 0, 0, 4'b0000, VL); b = mkcfg(1, 0, 0, 4'b0000, VL); body = mk(80, 16'h8100, 16'h0007); end // enable 0->1
                    2: begin a = mkcfg(1, 1, 0, 4'b0001, VL); b = mkcfg(1, 0, 0, 4'b0001, VL); body = mk(80, 16'h0800); end            // untagged 1->0
                    3: begin a = mkcfg(1, 0, 0, 4'b0001, VL); b = mkcfg(1, 1, 0, 4'b0001, VL); body = mk(80, 16'h0800); end            // untagged 0->1
                    4: begin a = mkcfg(1, 0, 1, 4'b0000, VL); b = mkcfg(1, 0, 0, 4'b0000, VL); body = mk(80, 16'h8100, 16'h0000); end // priority 1->0
                    5: begin a = mkcfg(1, 0, 0, 4'b0000, VL); b = mkcfg(1, 0, 1, 4'b0000, VL); body = mk(80, 16'h8100, 16'h6000); end // priority 0->1
                    6: begin a = mkcfg(1, 0, 0, 4'b0001, VL); b = mkcfg(1, 0, 0, 4'b0000, VL); body = mk(80, 16'h8100, 16'h0007); end // mask cleared
                    7: begin a = mkcfg(1, 0, 0, 4'b0000, VL); b = mkcfg(1, 0, 0, 4'b0001, VL); body = mk(80, 16'h8100, 16'h0007); end // mask set
                    8: begin a = mkcfg(1, 0, 0, 4'b0001, VL); b = mkcfg(1, 0, 0, 4'b0001, vids4(8, 22, 333, 4094)); body = mk(80, 16'h8100, 16'h0007); end // entry removed
                    default: begin a = mkcfg(1, 0, 0, 4'b0001, VL); b = mkcfg(1, 0, 0, 4'b0001, vids4(8, 22, 333, 4094)); body = mk(80, 16'h8100, 16'h0008); end // entry added
                endcase
                set_cfg(a);
                rx1($sformatf("snapshot field %0d edit at wire octet %0d", f, offs[i]), body, 0, 0, offs[i], b);
                rx1($sformatf("snapshot field %0d next frame", f), body);     // next frame uses the edited pins
            end
        end
        // each list slot edited individually, both directions, early in the frame
        for (int s = 0; s < 4; s++) begin
            logic [47:0] v2; int vid_of[4] = '{7, 22, 333, 4094};
            v2 = VL; v2[12 * s +: 12] = 12'd1000 + 12'(s);
            foreach (offs[i]) begin
                if (offs[i] < 5) continue;
                set_cfg(mkcfg(1, 0, 0, 4'b1111, VL));
                rx1($sformatf("slot %0d removed at %0d", s, offs[i]), mk(64, 16'h8100, 16'(vid_of[s])), 0, 0, offs[i], mkcfg(1, 0, 0, 4'b1111, v2));
                rx1("slot removed next", mk(64, 16'h8100, 16'(vid_of[s])));
                rx1($sformatf("slot %0d restored at %0d", s, offs[i]), mk(64, 16'h8100, 16'(vid_of[s])), 0, 0, offs[i], mkcfg(1, 0, 0, 4'b1111, VL));
                rx1("slot restored next", mk(64, 16'h8100, 16'(vid_of[s])));
                set_cfg(mkcfg(1, 0, 0, 4'b1111 ^ (4'b0001 << s), VL));
                rx1($sformatf("slot %0d mask set at %0d", s, offs[i]), mk(64, 16'h8100, 16'(vid_of[s])), 0, 0, offs[i], mkcfg(1, 0, 0, 4'b1111, VL));
                rx1("slot mask set next", mk(64, 16'h8100, 16'(vid_of[s])));
            end
        end
        // edits on short frames (snapshot edge may fall into FCS or idle)
        for (int l = 1; l <= 8; l++) begin
            set_cfg(mkcfg(0, 0, 0, 0, VL));
            rx1($sformatf("short L=%0d enable edit at 7", l), mk(l, 16'h0800), 0, 0, 7, mkcfg(1, 0, 0, 0, VL));
            set_cfg(mkcfg(0, 0, 0, 0, VL));
            rx1($sformatf("short L=%0d enable edit at 6", l), mk(l, 16'h0800), 0, 0, 6, mkcfg(1, 0, 0, 0, VL));
        end
    endtask

    task automatic t_rx_backpressure();
        // D.3: A (A007) stalled on its terminal beat while B (1016) is queued
        set_cfg(mkcfg(1, 1, 0, 4'b0011, VL));
        rdy_mode = 0;
        rx_frame(mk(80, 16'h8100, 16'hA007));
        rx_frame(mk(80, 16'h8100, 16'h1016, 16'h0800, 1));
        repeat (30) @(negedge logic_clk);
        term_stall = 13; rdy_mode = 1;
        wait_rx(); check_rx("D.3 terminal stall");
        if (max_term_stall < 11) err($sformatf("terminal stall only %0d cycles", max_term_stall));
        // terminal stalled while later frames with other metadata keep arriving
        term_stall = 150; rdy_mode = 1;
        rx_frame(mk(60, 16'h8100, 16'hF007));
        rx_frame(mk(60, 16'h0800, 0, 0, 2));
        rx_frame(mk(64, 16'h8100, 16'h3016, 16'h0800, 3));
        set_cfg(mkcfg(0, 0, 0, 4'b0011, VL));
        rx_frame(mk(70, 16'h8100, 16'hA007, 16'h0800, 4));       // bypass after tagged
        set_cfg(mkcfg(1, 1, 0, 4'b0011, VL));
        rx_frame(mk(18, 16'h8100, 16'h5007, 16'h0800, 5));
        rx_frame(mk(14, 16'h0800, 0, 0, 6));
        wait_rx(); check_rx("mixed metadata under stall");
        // full-frame backpressure then drain with pauses / random ready
        term_stall = 0; rdy_mode = 0;
        rx_frame(mk(80, 16'h8100, 16'h1007));
        repeat (40) @(negedge logic_clk);
        if (n_rx_gf != exp_rx_frames) err("commit not reported while sink held");
        rdy_mode = 3; wait_rx(); check_rx("full-frame backpressure");
        rdy_mode = 2; rdy_pct = 30; term_stall = 3;
        for (int k = 0; k < 12; k++) rx_frame(mk(60 + 7 * k, (k % 3 == 0) ? 16'h0800 : 16'h8100, 16'(16'h2007 + 16'h1000 * k + (k & 1) * 15), 16'h0800, k));
        wait_rx(); check_rx("random ready");
        term_stall = 0;
    endtask

    // G.1 / G.2: retained good frames, a following discarded frame, recovery
    task automatic t_rx_overlap();
        for (int v = 0; v < 6; v++) begin
            bq_t c; int corrupt; int eoff;
            set_cfg(mkcfg(1, 1, 0, 4'b0011, VL));
            corrupt = 0; eoff = 0;
            case (v)
                0: begin c = mk(300, 16'h8100, 16'h0007, 16'h0800, 9); corrupt = 1; eoff = 7; end   // bad FCS
                1: begin c = mk(300, 16'h8100, 16'h0009, 16'h0800, 9); end                          // policy denied
                2: begin c = mk(300, 16'h8100, 16'h0007, 16'h0800, 9); corrupt = 2; eoff = 150; end // GMII error
                3: begin c = mk(1518, 16'h0800, 0, 0, 9); corrupt = 1; eoff = 31; end
                4: begin c = mk(1200, 16'h88A8, 0, 0, 9); end
                default: begin c = mk(16, 16'h8100, 16'h0007, 16'h0800, 9); end                     // truncated tag
            endcase
            // G.1: A, B complete while the sink is held; C discarded; D good
            rdy_mode = 0;
            rx_frame(mk(200, 16'h8100, 16'hA007, 16'h0800, 1));
            rx_frame(mk(90, 16'h0800, 0, 0, 2));
            rx_frame(c, corrupt, eoff);
            rx_frame(mk(120, 16'h8100, 16'h3016, 16'h0800, 4));
            repeat (20) @(negedge logic_clk);
            rdy_mode = 1; wait_rx(); check_rx($sformatf("G.1 variant %0d", v));
            // G.2: release the sink while C is still arriving
            rdy_mode = 0;
            rx_frame(mk(200, 16'h8100, 16'hB007, 16'h0800, 5));
            rx_frame(mk(90, 16'h8100, 16'h4016, 16'h0800, 6));
            fork
                rx_frame(c, corrupt, eoff);
                begin repeat (8 + c.size() / 3) @(negedge rx_clk); rdy_mode = 1; end
            join
            wait_rx(); check_rx($sformatf("G.2 variant %0d", v));
            // same again with the sink ready throughout and minimum IFG
            rx_frame(mk(64, 16'h0800, 0, 0, 7));
            rx_frame(c, corrupt, eoff);
            rx_frame(mk(64, 16'h8100, 16'h0007, 16'h0800, 8));
            rx_frame(c, corrupt, eoff);
            rx_frame(c, corrupt, eoff);
            rx_frame(mk(61, 16'h8100, 16'hE016, 16'h0800, 9));
            wait_rx(); check_rx($sformatf("ready-through variant %0d", v));
        end
    endtask

    // G.3: exhaust the RX FIFO, earlier frames stay intact, recovery afterwards
    task automatic t_rx_overflow();
        int must, base;
        for (int round = 0; round < 3; round++) begin
            int flen;
            base = rx_frames_seen;
            flen = (round == 0) ? 400 : (round == 1) ? 1518 : 97;
            set_cfg(mkcfg(1, 1, 0, 4'b0011, VL));
            rdy_mode = 0; lenient = 1;
            must = 3400 / flen;                    // frames that certainly fit below capacity
            for (int k = 0; k < (2 * 4096) / flen + 3; k++) begin
                bq_t b;
                b = mk(flen + (k % 3), (k % 2) ? 16'h8100 : 16'h0800, 16'(16'h2007 + 16'h1000 * (k % 5) + (k % 2) * 15), 16'h0800, k);
                b[0] = 8'(k);                      // frame index, lets the scoreboard identify survivors
                rx_frame(b);
            end
            if (round == 2) begin
                // a discarded (bad / denied) frame while full must not disturb retained ones
                rx_frame(mk(300, 16'h8100, 16'h0007, 16'h0800, 77), 1, 3);
            end
            repeat (50) @(negedge logic_clk);
            if (n_rx_of == 0) err("overflow round: rx_fifo_overflow never reported");
            rdy_mode = (round == 1) ? 2 : 1; rdy_pct = 60;
            begin
                int t; t = 0;
                // lenient drain: wait until the output has been idle for a while
                while (t < 400) begin @(negedge logic_clk); t = rx_axis_tvalid ? 0 : t + 1; end
            end
            if (rx_frames_seen - base < must) err($sformatf("overflow round %0d: only %0d frames survived, at least %0d were retained", round, rx_frames_seen - base, must));
            if (rx_skipped == 0 && rxf_len.size() == 0) err("overflow round: nothing was discarded - stimulus too small");
            // whatever remains in the expectation queue was dropped whole
            while (rxf_len.size() > 0) rx_skip_frame();
            if (drops != exp_drops) err($sformatf("overflow round %0d: VLAN drop samples %0d expected %0d", round, drops, exp_drops));
            $display("INFO overflow round %0d: delivered=%0d (>= %0d required) skipped=%0d overflow events=%0d", round, rx_frames_seen - base, must, rx_skipped, n_rx_of);
            // strict again: subsequent supported good frames are deliverable
            lenient = 0;
            exp_rx_frames = rx_frames_seen; n_rx_gf = rx_frames_seen; n_rx_of = 0; rx_skipped = 0;
            exp_badfcs = n_badfcs; exp_badframe = n_badframe;
            rx_frame(mk(1518, 16'h8100, 16'h7007, 16'h0800, 3));
            rx_frame(mk(60, 16'h0800, 0, 0, 4));
            rx_frame(mk(64, 16'h8100, 16'h0009, 16'h0800, 5));      // denied
            rx_frame(mk(64, 16'h8100, 16'h0016, 16'h0800, 6));
            wait_rx(); check_rx($sformatf("after overflow round %0d", round));
        end
    endtask

    task automatic t_reset();
        for (int r = 0; r < 4; r++) begin
            // TX: reset during padding of a 42-byte frame (burst abandoned)
            @(negedge logic_clk); send_tx(pat(42));
            begin
                int t; t = 0;
                while (!gmii_tx_en && t < 2000) begin @(negedge tx_clk); t++; end
                repeat (8 + 42 + 4 + r) @(negedge tx_clk);
            end
            do_reset(r);
            @(negedge logic_clk); send_tx(pat(42)); send_tx(pat(61));
            wait_tx(); check_tx($sformatf("TX after reset in padding (order %0d)", r));
            // TX: reset with queued frames and a partial input frame
            @(negedge logic_clk);
            send_tx(pat(300)); send_tx(pat(200)); send_tx(pat(100));
            tx_axis_tvalid = 1; tx_axis_tdata = 8'hEE; tx_axis_tlast = 0;
            repeat (20) @(negedge logic_clk);
            do_reset(r + 1);
            @(negedge logic_clk); send_tx(pat(59)); send_tx(pat(14));
            wait_tx(); check_tx("TX after reset with queued frames");

            // RX: reset in the middle of a C-tag header (after the TCI high byte)
            set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
            rdy_mode = 1;
            send_rx_wire(mk(80, 16'h8100, 16'h0008), 0, 0, 12, -1, 0, 21 + r);
            do_reset(r + 2);
            rx1("RX after reset in tag header", mk(80, 16'h8100, 16'hC007));
            rx1("RX untagged denied after reset", mk(80, 16'h0800));
            // RX: reset with a tagged terminal beat stalled and more frames queued
            rdy_mode = 1; term_stall = 100000;
            rx_frame(mk(64, 16'h8100, 16'hA007));
            rx_frame(mk(64, 16'h8100, 16'hB007, 16'h0800, 1));
            repeat (60) @(negedge logic_clk);
            if (!(rx_axis_tvalid && rx_axis_tlast)) err("reset test: terminal beat not presented before reset");
            rdy_mode = 0;
            do_reset(r + 3);
            term_stall = 0;
            set_cfg(mkcfg(1, 1, 0, 4'b0010, VL));
            rx_frame(mk(60, 16'h0800, 0, 0, 2));
            rx_frame(mk(72, 16'h8100, 16'h5016, 16'h0800, 3));
            repeat (20) @(negedge logic_clk);
            rdy_mode = 1; wait_rx(); check_rx("RX after reset with stalled terminal");
            // RX: reset while a denied frame and a partial frame are in flight,
            // sink held; no stale drop pulse or bytes may appear afterwards
            set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
            rdy_mode = 0;
            rx_frame(mk(200, 16'h8100, 16'h0007));
            send_rx_wire(mk(300, 16'h0800), 0, 0, 12, -1, 0, 290 + r);
            do_reset(r);
            repeat (30) @(negedge rx_clk);
            if (drops != 0) err("stale rx_vlan_drop after reset settling");
            rdy_mode = 1;
            rx1("RX good after reset", mk(64, 16'h8100, 16'h0007));
            rx1("RX denied after reset", mk(64, 16'h8100, 16'h0008));
            // both directions active at reset
            fork
                begin @(negedge logic_clk); send_tx(pat(900)); end
                send_rx_wire(mk(900, 16'h8100, 16'h0007), 0, 0, 12, -1, 0, 500);
            join
            do_reset(r + 1);
            fork
                begin @(negedge logic_clk); send_tx(pat(64)); send_tx(pat(15)); end
                begin rx_frame(mk(64, 16'h8100, 16'h0007)); rx_frame(mk(64, 16'h0800)); end
            join
            wait_tx(); wait_rx(); check_tx("duplex TX after reset"); check_rx("duplex RX after reset");
        end
    endtask

    // Randomised full-duplex stress.  Transfers several FIFO capacities in each
    // direction (address wrap), mixing admitted, denied, corrupt and bad frames.
    function automatic bq_t rand_rx_body();
        bq_t b; int len, r; logic [15:0] outer, tci, inner; int vp[8] = '{7, 22, 333, 4094, 0, 4095, 1, 8};
        r = rnd_rx() % 100;
        if (r < 22) len = 1 + rnd_rx() % 22;
        else if (r < 60) len = 60 + rnd_rx() % 140;
        else if (r < 85) len = 60 + rnd_rx() % 1459;
        else if (r < 92) len = 1518;
        else len = 59 + rnd_rx() % 4;
        for (int i = 0; i < len; i++) b.push_back(8'(rnd_rx()));
        r = rnd_rx() % 100;
        if (r < 45) outer = 16'h8100;
        else if (r < 55) outer = 16'h88A8;
        else if (r < 80) outer = 16'h0800;
        else if (r < 90) outer = 16'(rnd_rx());
        else outer = (rnd_rx() & 1) ? 16'h8101 : 16'h88A9;
        r = rnd_rx() % 100;
        tci = {4'(rnd_rx()), (r < 75) ? 12'(vp[rnd_rx() % 8]) : 12'(rnd_rx())};
        r = rnd_rx() % 100;
        inner = (r < 78) ? 16'h0800 : (r < 86) ? 16'h8100 : (r < 94) ? 16'h88A8 : 16'(rnd_rx());
        if (len > 12) b[12] = outer[15:8];
        if (len > 13) b[13] = outer[7:0];
        if (outer == 16'h8100) begin
            if (len > 14) b[14] = tci[15:8];
            if (len > 15) b[15] = tci[7:0];
            if (len > 16) b[16] = inner[15:8];
            if (len > 17) b[17] = inner[7:0];
        end
        return b;
    endfunction
    function automatic logic [54:0] rand_cfg();
        int vp[8] = '{7, 22, 333, 4094, 0, 4095, 1, 8};
        return mkcfg((rnd_rx() % 5) != 0, rnd_rx() & 1, rnd_rx() & 1, 4'(rnd_rx()),
                     vids4(vp[rnd_rx() % 8], vp[rnd_rx() % 8], vp[rnd_rx() % 8], vp[rnd_rx() % 8]));
    endfunction

    task automatic t_random(input int n_rx, input int n_tx);
        pace = 1; rdy_mode = 2; rdy_pct = 85; term_stall = 0;
        fork
            begin : rx_side
                for (int k = 0; k < n_rx; k++) begin
                    bq_t b; int c, eo, uo, ifg; logic [54:0] nc;
                    if (rnd_rx() % 3 == 0) set_cfg(rand_cfg());
                    b = rand_rx_body();
                    c = 0; eo = 0;
                    if (rnd_rx() % 7 == 0) begin
                        c = 1 + rnd_rx() % 3;
                        eo = (c == 1) ? rnd_rx() % 32 : (c == 2) ? rnd_rx() % b.size() : rnd_rx() % 4;
                    end
                    uo = -1; nc = rand_cfg();
                    if (rnd_rx() % 6 == 0) uo = rnd_rx() % 24;
                    ifg = 12 + ((rnd_rx() % 4 == 0) ? rnd_rx() % 60 : 0);
                    rx_frame(b, c, eo, ifg, uo, nc);
                    if (k % 23 == 22) begin rdy_pct = 40 + rnd_rx() % 61; term_stall = rnd_rx() % 4; end
                end
            end
            begin : tx_side
                @(negedge logic_clk);
                for (int k = 0; k < n_tx; k++) begin
                    bq_t b; int len, r;
                    r = rnd_tx() % 100;
                    if (r < 35) len = 14 + rnd_tx() % 60;
                    else if (r < 50) len = 57 + rnd_tx() % 6;
                    else if (r < 85) len = 60 + rnd_tx() % 400;
                    else len = 60 + rnd_tx() % 1459;
                    for (int i = 0; i < len; i++) b.push_back(8'(rnd_tx()));
                    send_tx(b, (rnd_tx() % 6) == 0, (rnd_tx() % 3 == 0) ? 2 : 0);
                    if (rnd_tx() % 5 == 0) repeat (rnd_tx() % 300) @(negedge logic_clk);
                end
            end
        join
        rdy_pct = 100;
        wait_tx(); wait_rx(200);
        check_tx("random duplex TX"); check_rx("random duplex RX");
        $display("INFO random: rx frames delivered=%0d bytes=%0d drops=%0d badfcs=%0d | tx frames=%0d bytes=%0d bad=%0d",
                 rx_frames_seen, rx_bytes_seen, drops, n_badfcs, tx_frames_seen, tx_bytes_seen, exp_tx_bad);
        if (rx_bytes_seen < 2 * 4096 + 512) err($sformatf("random: only %0d RX bytes delivered, need > 2 capacities", rx_bytes_seen));
        if (tx_bytes_seen < 2 * 4096 + 512) err($sformatf("random: only %0d TX bytes transmitted, need > 2 capacities", tx_bytes_seen));
        pace = 0;
    endtask

    // Circular reuse with deterministic batches: admitted + discarded frames,
    // drained between batches, more than three capacities per direction.
    task automatic t_wrap();
        set_cfg(mkcfg(1, 1, 0, 4'b0101, VL));
        for (int batch = 0; batch < 14; batch++) begin
            rdy_mode = 0;
            fork
                begin
                    rx_frame(mk(700 + batch, 16'h8100, 16'(16'h1007 + 16'h1000 * batch), 16'h0800, batch));
                    rx_frame(mk(300, 16'h8100, 16'h0016, 16'h0800, batch + 1));        // denied (slot 1 invalid)
                    rx_frame(mk(500 + 3 * batch, 16'h0800, 0, 0, batch + 2));
                    rx_frame(mk(350, 16'h0800, 0, 0, batch + 3), 1, batch);            // bad FCS
                    rx_frame(mk(260, 16'h8100, 16'h614D, 16'h0800, batch + 4));
                end
                begin
                    @(negedge logic_clk);
                    send_tx(mk(600 + batch, 16'h0800, 0, 0, batch));
                    send_tx(mk(200, 16'h0800, 0, 0, batch + 1), 1);
                    send_tx(mk(500 - batch, 16'h0800, 0, 0, batch + 2), 0, (batch % 2) ? 2 : 0);
                    send_tx(mk(45 + batch, 16'h0800, 0, 0, batch + 3));
                end
            join
            repeat (5 * (batch % 4)) @(negedge logic_clk);
            rdy_mode = (batch % 3 == 0) ? 3 : 1;
            wait_rx(20); wait_tx(10);
            check_rx($sformatf("wrap batch %0d", batch)); check_tx($sformatf("wrap batch %0d", batch));
        end
        if (rx_bytes_seen < 3 * 4096) err("wrap: fewer than three capacities of RX data");
        if (tx_bytes_seen < 3 * 4096) err("wrap: fewer than three capacities of TX data");
    endtask

    // Full-duplex independence (D.11): alternating admitted/denied RX with a
    // stalled sink while queued TX frames keep flowing.
    task automatic t_duplex();
        set_cfg(mkcfg(1, 0, 0, 4'b0001, VL));
        rdy_mode = 0;
        fork
            for (int k = 0; k < 16; k++)
                rx_frame(mk(61 + k, 16'h8100, (k & 1) ? 16'h0008 : 16'(16'h0007 | (k << 12)), 16'h0800, k));
            begin
                @(negedge logic_clk);
                for (int k = 0; k < 16; k++) send_tx(mk(61 - (k % 6), 16'h0800, 0, 0, k), k % 5 == 4);
            end
        join
        wait_tx();
        check_tx("duplex TX with RX stalled");
        rdy_mode = 3; wait_rx(); check_rx("duplex RX");
    endtask

    // ------------------------------------------------------------------
    initial begin
        string t;
        t = "all";
        void'($value$plusargs("TEST=%s", t));
        void'($value$plusargs("SEED=%d", seed));
        cur_test = t;
        s_rx = 32'h9E3779B9 ^ (seed * 32'd2654435761); if (s_rx == 0) s_rx = 1;
        s_tx = 32'h7F4A7C15 ^ (seed * 32'd40503);      if (s_tx == 0) s_tx = 2;
        s_rdy = 32'h1234ABCD ^ (seed * 32'd69069);     if (s_rdy == 0) s_rdy = 3;
        $display("TEST_START %s seed=%0d logic_half_ns=%0.4f rx_phase_ns=%0.3f tx_phase_ns=%0.3f", t, seed, logic_half_ns, rx_phase_ns, tx_phase_ns);
        do_reset(seed);
        case (t)
            "tx_lengths":      t_tx_lengths();
            "tx_queue":        t_tx_queue();
            "rx_basic":        t_rx_basic();
            "rx_policy":       t_rx_policy();
            "rx_short":        t_rx_short();
            "rx_snapshot":     t_rx_snapshot();
            "rx_backpressure": t_rx_backpressure();
            "rx_overlap":      t_rx_overlap();
            "rx_overflow":     t_rx_overflow();
            "reset":           t_reset();
            "wrap":            t_wrap();
            "duplex":          t_duplex();
            "random":          t_random(260, 200);
            default: begin err($sformatf("unknown test %s", t)); end
        endcase
        repeat (50) @(negedge logic_clk);
        if (rxq_data.size() != 0) err("end of test: undelivered expected RX bytes");
        if (txq_len.size() != 0) err("end of test: untransmitted committed TX frames");
        if (errors == 0) begin
            $display("TEST_PASS %s seed=%0d", t, seed);
            $finish;
        end else begin
            $display("TEST_FAIL %s seed=%0d errors=%0d", t, seed, errors);
            $fatal(1, "test failed");
        end
    end

    // global watchdog
    initial begin
        #(400_000_000);
        $display("TEST_FAIL watchdog timeout");
        $fatal(1, "watchdog");
    end
endmodule
