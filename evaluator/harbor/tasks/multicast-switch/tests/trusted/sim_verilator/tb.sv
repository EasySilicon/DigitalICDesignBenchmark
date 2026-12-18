`timescale 1ns/1ps
module tb;
    logic clk=0, rst_n=0;
    always #5 clk=~clk;
    logic [3:0] in_valid,in_ready,in_last,out_valid,out_ready,out_last;
    logic [3:0][31:0] in_data,out_data;
    logic [3:0][3:0] in_dest;
    logic [3:0][1:0] out_source;

    multicast_switch dut (.*);

    int cases_passed=0, perf_cycles=0, salt=0;
    bit [31:0] rng;
    function automatic bit [31:0] next_random();
        rng^=rng<<13;
        rng^=rng>>17;
        rng^=rng<<5;
        return rng;
    endfunction
    function automatic int packet_length(input int mode, src, seq);
        if (mode==2) return 1;
        return 1+((seq*7+src*3+mode*5)%4);
    endfunction
    function automatic bit [3:0] destinations(input int mode, src, seq);
        if (mode==0) begin
            if (src==0) return seq==0 ? 4'b0001 : 4'b0010;
            return 4'(1<<src);
        end
        if (mode==2) return 4'b0001;
        return 4'(1+((7*seq+9*src+11*mode)%15));
    endfunction
    function automatic bit [31:0] payload(input int mode, src, seq, flit);
        return (32'h6db0a15e ^ (32'(mode)*32'h8946aeb9))
            + 32'(src)*32'h871c4b21 + 32'(seq)*32'h9e3779b9 + 32'(flit)*32'h097c9df5;
    endfunction

    task automatic reset_dut();
        @(negedge clk);
        rst_n=0; in_valid=0; in_last=0; in_data=0; in_dest=0; out_ready=0;
        #1;
        if (in_ready!==0 || out_valid!==0) $fatal(1,"reset is not quiescent");
        @(negedge clk);
        rst_n=1;
    endtask

    task automatic run_case(input int mode, n, cut_at);
        int rx_packet[0:3], rx_flit[0:3], next_packet[0:3][0:3];
        int tx_flit[0:3], bypassed[0:3][0:3];
        int active_owner[0:3];
        bit [3:0] present, held;
        bit [3:0][34:0] prev_payload;
        bit [31:0] dice;
        int total, remaining, idle, tick;

        reset_dut();
        rng=32'h4b710ca5 ^ (32'(salt+mode)*32'h783319d1);
        present=0; held=0; prev_payload=0; idle=0; remaining=0;
        for (int src=0; src<4; ++src) begin
            rx_packet[src]=0; rx_flit[src]=0;
            for (int dst=0; dst<4; ++dst) begin
                next_packet[dst][src]=0; bypassed[dst][src]=0;
            end
            for (int nseq=0; nseq<n; ++nseq) begin
                bit [3:0] mask;
                mask=destinations(mode,src,nseq);
                remaining += packet_length(mode,src,nseq)*int'($countones(mask));
            end
        end
        total=remaining;
        for (int dst=0; dst<4; ++dst) begin
            tx_flit[dst]=0; active_owner[dst]=-1;
        end
        for (tick=0; tick<2500 && idle<6; ++tick) begin
            @(negedge clk);
            dice=next_random();
            for (int src=0; src<4; ++src) begin
                if (!present[src] && rx_packet[src]<n &&
                        (mode==0 || mode==2 || dice[src*2+:2]!=0))
                    present[src]=1;
                in_valid[src]=present[src];
                in_data[src]=payload(mode,src,rx_packet[src],rx_flit[src]);
                in_last[src]=rx_flit[src]==packet_length(mode,src,rx_packet[src])-1;
                in_dest[src]=rx_flit[src]==0 ? destinations(mode,src,rx_packet[src]) :
                                                        ~destinations(mode,src,rx_packet[src]);
            end
            for (int dst=0; dst<4; ++dst) begin
                for (int src=0; src<4; ++src) begin
                    while (next_packet[dst][src]<n &&
                            ((destinations(mode,src,next_packet[dst][src]) & 4'(1<<dst))==0))
                        next_packet[dst][src]++;
                end
                if (mode==0) out_ready[dst]=(dst!=0 || tick>=60);
                else if (mode==2) out_ready[dst]=1;
                else if (cut_at!=0) out_ready[dst]=0;
                else out_ready[dst]=(dice[12+3*dst+:3]>=2);
            end

            @(posedge clk);
            for (int src=0; src<4; ++src) begin
                if (in_valid[src] && in_ready[src]) begin
                    present[src]=0;
                    if (in_last[src]) begin rx_flit[src]=0; rx_packet[src]++; end
                    else rx_flit[src]++;
                end
            end
            for (int dst=0; dst<4; ++dst) begin
                if (held[dst] && (!out_valid[dst] ||
                        prev_payload[dst] !== {out_source[dst],out_last[dst],out_data[dst]}))
                    $fatal(1,"output changed under backpressure dst=%0d",dst);
                held[dst]=out_valid[dst] && !out_ready[dst];
                prev_payload[dst]={out_source[dst],out_last[dst],out_data[dst]};
                if (out_valid[dst]) begin
                    int src, seq, flit;
                    bit expected_last;
                    src=int'(out_source[dst]); seq=next_packet[dst][src]; flit=tx_flit[dst];
                    if (seq>=n || seq>=rx_packet[src]) $fatal(1,"unexpected, duplicate, or early output");
                    if (active_owner[dst]>=0 && active_owner[dst]!=src)
                        $fatal(1,"interleaved packets on destination");
                    expected_last=flit==packet_length(mode,src,seq)-1;
                    if (out_last[dst]!==expected_last ||
                        out_data[dst]!==payload(mode,src,seq,flit))
                        $fatal(1,"duplicate, corrupted or misordered packet mode=%0d dst=%0d src=%0d seq=%0d flit=%0d",
                               mode,dst,src,seq,flit);
                    if (out_ready[dst]) begin
                        if (mode==2 && flit==0) begin
                            for (int other=0; other<4; ++other) begin
                                if (other==src || next_packet[dst][other]>=rx_packet[other])
                                    bypassed[dst][other]=0;
                                else if (++bypassed[dst][other]>3)
                                    $fatal(1,"starvation at output arbitration");
                            end
                        end
                        remaining--;
                        if (expected_last) begin
                            next_packet[dst][src]++;
                            active_owner[dst]=-1;
                            tx_flit[dst]=0;
                        end else begin
                            active_owner[dst]=src;
                            tx_flit[dst]++;
                        end
                    end
                end
            end

            if (mode==0 && tick==49 && next_packet[1][0]<2)
                $fatal(1,"stalled output blocked a disjoint younger packet");
            if (cut_at!=0 && tick==cut_at) begin
                if (rx_packet[0]==0 || remaining!=total) $fatal(1,"invalid reset stimulus");
                reset_dut();
                out_ready='1;
                repeat (8) begin
                    @(posedge clk);
                    if (out_valid!=0) $fatal(1,"stale output after reset");
                end
                ++cases_passed;
                return;
            end
            if (remaining==0) begin
                if (idle==0 && mode==1) perf_cycles=tick+1;
                idle++;
            end
        end
        if (remaining!=0) $fatal(1,"end-to-end timeout mode=%0d remaining=%0d",mode,remaining);
        ++cases_passed;
    endtask

    initial begin
        int selected;
        selected=-1;
        void'($value$plusargs("case=%d",selected));
        if (selected>=20) $fatal(1,"unknown scenario index");
        void'($value$plusargs("seed=%d",salt));
        if (selected<0 || selected==0) run_case(0,2,0);
        if (selected<0 || selected==1) run_case(1,16,0);
        if (selected<0 || selected==2) run_case(2,12,0);
        for (int mode=3; mode<18; ++mode)
            if (selected<0 || selected==mode) run_case(mode,5+mode%8,0);
        if (selected<0 || selected==18) run_case(19,12,18);
        if (selected<0 || selected==19) run_case(20,8,0);
        $display("PASS %0d",cases_passed);
        $display("PERF_CYCLES %0d",perf_cycles);
        $finish;
    end
endmodule
