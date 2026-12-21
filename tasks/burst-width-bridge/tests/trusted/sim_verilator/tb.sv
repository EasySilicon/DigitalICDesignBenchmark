`timescale 1ns/1ps
module tb;
    logic clk = 0;
    always #5 clk = ~clk;
    logic rst_n = 0;

    logic cmd_valid, cmd_ready, cmd_write;
    logic [1:0] cmd_tag, cmd_words_m1;
    logic [31:0] cmd_addr;
    logic [127:0] cmd_data;
    logic [15:0] cmd_strb;
    logic req_valid, req_ready, req_write;
    logic [1:0] req_tag, req_index;
    logic [31:0] req_addr;
    logic [63:0] req_data;
    logic [7:0] req_strb;
    logic rsp_valid, rsp_ready, rsp_error;
    logic [1:0] rsp_tag, rsp_index;
    logic [63:0] rsp_data;
    logic done_valid, done_ready, done_error;
    logic [1:0] done_tag;
    logic [127:0] done_data;
    burst_width_bridge dut (.*);

    int sequence_at_tag [0:3], issue_count [0:3], return_count [0:3];
    bit waiting_response [0:3][0:2];
    int available_cycle [0:3][0:2];
    int cases_passed = 0, perf_cycles = 0, salt = 0;
    bit [31:0] rng;

    function automatic bit [31:0] next_random();
        rng ^= rng << 13;
        rng ^= rng >> 17;
        rng ^= rng << 5;
        return rng;
    endfunction

    function automatic int words(input int seq, mode);
        return mode==0 ? 1 : 1+((seq*3+mode)%4);
    endfunction

    function automatic bit [31:0] address(input int seq, mode);
        bit [31:0] page;
        page = 32'h20000 + 32'(seq) * 32'h2000;
        if (mode==0) return page;
        case ((seq+mode)%4)
            0: return page+32'hfffc;
            1: return page+32'h0ff8;
            2: return page+32'h0084;
            default: return page+32'h0080;
        endcase
    endfunction

    function automatic bit writing(input int seq, mode);
        return mode!=0 && (seq+mode)%3!=0;
    endfunction

    function automatic int beats(input int seq, mode);
        bit [31:0] addr;
        addr=address(seq,mode);
        return (1+int'(addr[2])+words(seq,mode))/2;
    endfunction

    function automatic bit [31:0] word_data(input int seq, mode, index);
        return (32'h4a3dcb28 ^ (32'(seq)*32'h9e3779b9))
              + 32'(mode)*32'h87a16b23 + 32'(index)*32'h17654183;
    endfunction

    function automatic bit [3:0] word_mask(input int seq, mode, index);
        return 4'((seq*13+mode*7+index*11)%16);
    endfunction

    function automatic bit [31:0] read_word(input bit [31:0] addr);
        return (addr^32'h4895c31a)*32'h7f914b65 ^ {addr[8:0],addr[31:9]};
    endfunction

    function automatic bit failing_beat(input int seq, mode, index);
        if (mode<=1) return 0;
        return (seq+mode*5+index*9)%7==0;
    endfunction

    task automatic reset_dut();
        @(negedge clk);
        rst_n=0;
        cmd_valid=0; cmd_tag=0; cmd_write=0; cmd_addr=0; cmd_words_m1=0; cmd_data=0; cmd_strb=0;
        req_ready=0; rsp_valid=0; rsp_tag=0; rsp_index=0; rsp_data=0; rsp_error=0; done_ready=0;
        #1;
        if (cmd_ready || req_valid || rsp_ready || done_valid) $fatal(1,"reset is not quiescent");
        @(negedge clk);
        rst_n=1;
    endtask

    task automatic run_case(input int mode, n, cut_at);
        int accepted, completed, first_command, ticks, chosen_tag, chosen_index;
        bit send_cmd, send_rsp, req_held, done_held;
        bit [108:0] previous_req;
        bit [130:0] previous_done;
        bit [31:0] random_word;
        bit [3:0] requested_tags;
        int idle_cycles;
        reset_dut();
        rng=32'hf81243a5 ^ (32'(mode+salt)*32'h243bc5f3);
        accepted=0; completed=0; first_command=-1; send_cmd=0; send_rsp=0;
        req_held=0; done_held=0; requested_tags=0; idle_cycles=0;
        for (int tag=0; tag<4; ++tag) begin
            sequence_at_tag[tag]=-1; issue_count[tag]=0; return_count[tag]=0;
            for (int i=0; i<3; ++i) begin
                waiting_response[tag][i]=0; available_cycle[tag][i]=0;
            end
        end
        for (ticks=0; ticks<3500 && idle_cycles<6; ++ticks) begin
            @(negedge clk);
            random_word=next_random();
            if (!send_cmd && accepted<n && (mode==0 || random_word[2:0]!=0)) begin
                send_cmd=1;
                cmd_tag=2'(accepted);
                cmd_write=writing(accepted,mode);
                cmd_addr=address(accepted,mode);
                cmd_words_m1=2'(words(accepted,mode)-1);
                for (int j=0; j<4; ++j) begin
                    cmd_data[32*j+:32]=word_data(accepted,mode,j);
                    cmd_strb[4*j+:4]=word_mask(accepted,mode,j);
                end
            end
            cmd_valid=send_cmd;
            req_ready=(mode==0 || random_word[6:4]!=0);
            done_ready=(mode==0 ? (ticks>=34) : random_word[12:8]>10);
            if (!send_rsp && cut_at==0 && (mode!=0 || ticks>=23) && (mode==0 || random_word[15:13]!=0)) begin
                chosen_tag=-1; chosen_index=-1;
                for (int k=0; k<4; ++k) begin
                    int tag;
                    tag=(mode==0 ? 3-k : (int'(random_word[17:16])+k)%4);
                    for (int j=2; j>=0; --j) begin
                        if (chosen_tag<0 && waiting_response[tag][j] && ticks>=available_cycle[tag][j]) begin
                            chosen_tag=tag; chosen_index=j;
                        end
                    end
                end
                if (chosen_tag>=0) begin
                    bit [31:0] beat_base;
                    send_rsp=1;
                    rsp_tag=2'(chosen_tag); rsp_index=2'(chosen_index);
                    beat_base=address(sequence_at_tag[chosen_tag],mode)&32'hfffffff8;
                    beat_base+=32'(8*chosen_index);
                    rsp_data={read_word(beat_base+4),read_word(beat_base)};
                    rsp_error=failing_beat(sequence_at_tag[chosen_tag],mode,chosen_index);
                end
            end
            rsp_valid=send_rsp;
            @(posedge clk);
            if (req_held && (!req_valid || previous_req !== {req_tag,req_index,req_write,req_addr,req_strb,req_data}))
                $fatal(1,"backend payload changed under backpressure");
            if (done_held && (!done_valid || previous_done !== {done_tag,done_error,done_data}))
                $fatal(1,"completion payload changed under backpressure");
            previous_req={req_tag,req_index,req_write,req_addr,req_strb,req_data};
            previous_done={done_tag,done_error,done_data};
            req_held=req_valid && !req_ready;
            done_held=done_valid && !done_ready;

            // A readiness promise for a pending command must precede its matching downstream request.
            if (cmd_valid && cmd_ready) begin
                if (sequence_at_tag[cmd_tag]!=-1) $fatal(1,"accepted reuse of live tag");
                if (first_command<0) first_command=ticks;
                sequence_at_tag[cmd_tag]=accepted++;
                issue_count[cmd_tag]=0;
                return_count[cmd_tag]=0;
                send_cmd=0;
            end

            // Check completeness before consuming this edge's new response.
            // An established ready/valid completion may coincide with the last response.
            if (done_valid) begin
                bit [31:0] base;
                bit [127:0] expected_data;
                bit expected_error, last_rsp_now;
                int existing, tag;
                if (completed>=accepted) $fatal(1,"completion has no accepted command");
                tag=completed%4;
                existing=return_count[tag];
                last_rsp_now=rsp_valid && rsp_ready && int'(rsp_tag)==tag;
                if (int'(done_tag)!=tag || sequence_at_tag[tag]!=completed ||
                     existing+int'(last_rsp_now)!=beats(completed,mode))
                    $fatal(1,"early or misordered completion mode=%0d seq=%0d",mode,completed);
                if (done_ready) begin
                    base=address(completed,mode); expected_data=0; expected_error=0;
                    for (int j=0; j<beats(completed,mode); ++j)
                        expected_error|=failing_beat(completed,mode,j);
                    if (!writing(completed,mode)) begin
                        for (int j=0; j<words(completed,mode); ++j)
                            if (!failing_beat(completed,mode,(int'(base[2])+j)/2))
                                expected_data[32*j+:32]=read_word(base+32'(4*j));
                    end
                    if (done_error!==expected_error || done_data!==expected_data)
                        $fatal(1,"completion payload/error mismatch mode=%0d seq=%0d",mode,completed);
                end
            end

            if (rsp_valid && rsp_ready) begin
                waiting_response[rsp_tag][rsp_index]=0;
                return_count[rsp_tag]++;
                send_rsp=0;
            end
            if (done_valid && done_ready) begin
                sequence_at_tag[done_tag]=-1;
                ++completed;
            end
            if (req_valid && req_ready) begin
                int seq, idx;
                bit [31:0] base;
                bit [7:0] expected_mask;
                bit [63:0] expected_write;
                seq = sequence_at_tag[req_tag]; idx=issue_count[req_tag];
                if (seq<0 || int'(req_index)!=idx || idx>=beats(seq,mode) || req_write!==writing(seq,mode))
                    $fatal(1,"unexpected backend transaction mode=%0d",mode);
                base=address(seq,mode);
                if (req_addr!==((base&32'hfffffff8)+32'(8*idx))) $fatal(1,"wrong aligned address");
                expected_mask=0; expected_write=0;
                if (req_write) begin
                    for (int lane=0; lane<2; ++lane) begin
                        int j;
                        j=2*idx+lane-int'(base[2]);
                        if (j>=0 && j<words(seq,mode)) begin
                            expected_mask[4*lane+:4]=word_mask(seq,mode,j);
                            expected_write[32*lane+:32]=word_data(seq,mode,j);
                        end
                    end
                end
                if (req_strb!==expected_mask) $fatal(1,"bad write byte mask");
                for (int byte_no=0; byte_no<8; ++byte_no)
                    if (expected_mask[byte_no] && req_data[8*byte_no+:8]!==expected_write[8*byte_no+:8])
                        $fatal(1,"incorrect enabled write byte");
                waiting_response[req_tag][idx]=1;
                available_cycle[req_tag][idx]=ticks+1+(mode==0 ? 0 : int'(random_word[22:18])%9);
                issue_count[req_tag]++;
                requested_tags[req_tag]=1;
            end
            if (mode==0 && first_command>=0 && ticks-first_command==16 && requested_tags!=4'hf)
                $fatal(1,"four-tag backend concurrency deadline missed");
            if (cut_at!=0 && ticks==cut_at) begin
                if (accepted==completed) $fatal(1,"reset test did not create in-flight work");
                reset_dut();
                req_ready=1;
                done_ready=1;
                repeat (8) begin
                    @(posedge clk);
                    if (req_valid || done_valid) $fatal(1,"stale transaction after reset");
                end
                ++cases_passed;
                return;
            end
            if (completed==n) begin
                if (idle_cycles==0 && mode==1) perf_cycles=ticks+1;
                idle_cycles++;
            end
        end
        if (completed!=n) $fatal(1,"end-to-end timeout mode=%0d accepted=%0d completed=%0d",mode,accepted,completed);
        ++cases_passed;
    endtask

    initial begin
        int selected;
        selected=-1;
        void'($value$plusargs("case=%d",selected));
        if (selected>=20) $fatal(1,"unknown scenario index");
        void'($value$plusargs("seed=%d",salt));
        if (selected<0 || selected==0) run_case(0,4,0);
        if (selected<0 || selected==1) run_case(1,40,0);
        for (int mode=2; mode<18; ++mode)
            if (selected<0 || selected==mode) run_case(mode,12+mode%7,0);
        if (selected<0 || selected==18) run_case(19,32,12);
        if (selected<0 || selected==19) run_case(20,11,0);
        $display("PASS %0d",cases_passed);
        $display("PERF_CYCLES %0d",perf_cycles);
        $finish;
    end
endmodule
