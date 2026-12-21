module tb;
    logic clk, rst_n, s_valid, s_ready, s_last, m_valid, m_ready, done_valid, done_ready;
    logic [7:0] s_data, m_data;
    logic [8:0] done_bytes;
    logic [1:0] done_status;
    canonical_decoder dut (.*);
    initial clk=0;
    always #5 clk=~clk;
    int selected, passed, perf_cycles, scenario, frame;
    int unsigned seed;
    function automatic int unsigned rnd();
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        return seed;
    endfunction
    logic [7:0] stream[512], expected[256];
    int lengths[8], codes[8], bitpos, nbytes, nout, status;
    bit follow[256];
    int required_bytes[256];
    task automatic bits_in(input int value, input int width);
        for (int k=width-1;k>=0;k--) begin
            if (bitpos%8==0) stream[bitpos/8]=0;
            stream[bitpos/8][7-bitpos%8]=value[k];
            bitpos++;
        end
    endtask
    task automatic header(input logic [31:0] table_bits);
        int num;
        bitpos=0;
        bits_in(int'(table_bits),32);
        num=0;
        for (int i=0;i<8;i++) lengths[i]=int'(table_bits[28-4*i+:4]);
        for (int len=1;len<=7;len++) begin
            num*=2;
            for (int i=0;i<8;i++) if (lengths[i]==len) begin
                codes[i]=num;
                num++;
            end
        end
    endtask
    task automatic emit_symbol(input int sym, input int arg);
        bits_in(codes[sym],lengths[sym]);
        if (sym==4 || sym==5) bits_in(arg,8);
        if (sym==6) bits_in(arg,4);
    endtask
    task automatic make_frame();
        logic [31:0] lens;
        int a,b,k,d,tmp;
        lens=32'h33333333;
        if (scenario==1) lens=32'h10000001;
        if (scenario==2 || scenario==20) lens=32'h00002222;
        if (scenario==3 || scenario==4 || scenario==21 || scenario==23) begin
            lens=32'h12345677;
            for (int i=0;i<20;i++) begin
                a=rnd()%8; b=rnd()%8;
                tmp=int'(lens[a*4+:4]); lens[a*4+:4]=lens[b*4+:4]; lens[b*4+:4]=4'(tmp);
            end
        end
        header(lens);
        case (scenario)
            0: begin
                for (int i=0;i<frame;i++) emit_symbol(i%4,0);
                emit_symbol(7,0);
            end
            1: begin repeat(frame*2) emit_symbol(0,0); emit_symbol(7,0); end
            5: begin
                header(32'h12345677);
                repeat(frame%8) emit_symbol(0,0);
                for (int v=0;v<256;v++) emit_symbol(4,v);
                emit_symbol(7,0);
            end
            6: begin header(32'h33333333); bitpos=8*(1+frame%3); end
            7: begin header(32'h11111111); repeat(frame) bits_in(0,8); end
            8: begin header(32'h44444444); repeat(frame) bits_in(255,8); end
            9: begin header(32'h22220000); repeat(frame) bits_in(255,8); end
            10: begin header(32'h83333333 | (frame<<4)); repeat(frame) bits_in(0,8); end
            11: begin repeat(frame%8) emit_symbol(2,0); emit_symbol(7,0); bits_in(1,1); end
            12: begin emit_symbol(7,0); repeat(frame+1) bits_in(rnd(),8); end
            13: begin repeat(frame) emit_symbol(4,rnd()); emit_symbol(6,13); emit_symbol(7,0); end
            14: begin repeat(frame) emit_symbol(1,0); emit_symbol(5,frame*16); emit_symbol(7,0); end
            15: begin repeat(frame) emit_symbol(1,0); bits_in(codes[5],3); end
            16: begin repeat(frame) emit_symbol(3,0); bits_in(codes[4],3); end
            17: begin repeat(16) emit_symbol(4,rnd()); emit_symbol(5,255); repeat(12) emit_symbol(6,15);
                repeat(frame) emit_symbol(3,0); emit_symbol(7,0); end
            18: begin repeat(16) emit_symbol(4,rnd()); emit_symbol(5,255); repeat(13) emit_symbol(6,15);
                repeat(frame) bits_in(rnd(),8); end
            19: begin repeat(256) emit_symbol(1,0); emit_symbol(6,2); emit_symbol(7,0); end
            22: begin repeat(frame*5) bits_in(rnd(),8); end
            default: begin
                repeat(16) emit_symbol(4,rnd());
                for (int j=0;j<15;j++) begin
                    d=j==0 ? frame%16 : rnd()%16;
                    k=rnd()%12;
                    if (j%3==0) emit_symbol(5,d*16+k);
                    else emit_symbol(6,k);
                    if (scenario==4) emit_symbol(rnd()%4,0);
                    else emit_symbol(4,rnd());
                end
                emit_symbol(7,0);
            end
        endcase
        nbytes=(bitpos+7)/8;
    endtask

    // Independent ordered leaf ranges in a depth-seven tree. Parse the actual wire bytes.
    function automatic int take(input int start_bit,input int len);
        int value;
        value=0;
        for (int i=start_bit;i<start_bit+len;i++) value=value*2+int'(stream[i/8][7-i%8]);
        return value;
    endfunction
    task automatic oracle();
        int lens[8], leaf[128], slots, cursor, sym, first, size, d, saved, value, copies, arg;
        nout=0; status=2;
        if (nbytes<4) return;
        status=1; slots=0;
        for (int i=0;i<8;i++) begin
            lens[i]=take(4*i,4);
            if (lens[i]>7) return;
        end
        if (lens[7]==0) return;
        for (int l=1;l<=7;l++) for (int i=0;i<8;i++) if (lens[i]==l) begin
            size=128>>l;
            if (slots+size>128) return;
            repeat(size) begin leaf[slots]=i; slots++; end
        end
        if (slots!=128) return;
        status=2; cursor=32; saved=0;
        while (cursor<nbytes*8) begin
            size=(nbytes*8-cursor<7) ? nbytes*8-cursor : 7;
            first=take(cursor,size)<<(7-size);
            sym=leaf[first];
            cursor+=lens[sym];
            if (cursor>nbytes*8) return;
            if (sym==7) begin
                status=(nbytes*8-cursor<8 && take(cursor,nbytes*8-cursor)==0) ? 0 : 1;
                return;
            end
            size=sym<4 ? 0 : (sym==6 ? 4 : 8);
            if (cursor+size>nbytes*8) return;
            arg=take(cursor,size);
            cursor+=size;
            if (sym==5) saved=arg/16+1;
            if (sym>=5 && (saved==0 || saved>nout)) begin status=1; return; end
            copies=sym<5 ? 1 : arg%16+3;
            for (int k=0;k<copies;k++) begin
                if (nout==256) begin status=3; return; end
                value=sym==4 ? arg : sym;
                if (sym>=5) value=int'(expected[nout-saved]);
                expected[nout]=8'(value);
                follow[nout]=k!=0;
                required_bytes[nout]=(cursor+7)/8;
                nout++;
            end
        end
    endtask
    task automatic reset();
        rst_n=0; s_valid=0; m_ready=0; done_ready=0;
        #2; if (s_ready || m_valid || done_valid) $fatal(1,"asynchronous reset");
        @(negedge clk); rst_n=1;
    endtask
    task automatic drive();
        int sent,received,ticks,credit;
        bit hold_input,hold_output,hold_done,fast,consecutive;
        logic [7:0] held;
        sent=0; received=0; ticks=0; credit=64+16*nbytes+2*nout;
        fast=scenario==23 || frame%3==0;
        hold_input=0; hold_output=0; hold_done=0; consecutive=0;
        while (ticks<12000 && credit>0) begin
            s_valid=sent<nbytes && (fast || hold_input || rnd()%3!=0);
            s_data=stream[sent]; s_last=sent==nbytes-1;
            // Present the next fixed header continuously across the frame boundary.
            if (scenario==20 && (sent==0 || (sent==nbytes && frame<15))) begin
                s_valid=1;
                s_data=0;
                s_last=0;
            end
            m_ready=fast || (ticks%29>6 && rnd()%3!=1);
            done_ready=fast || (ticks%13>4 && rnd()%4!=0);
            #2;
            ticks++; credit--;
            if (sent<nbytes && !s_valid) credit++;
            if (!m_ready || !done_ready) credit++;
            if (hold_output && (!m_valid || m_data!==held)) $fatal(1,"unstable data");
            if (hold_done && !done_valid) $fatal(1,"dropped done");
            if (sent==nbytes && s_valid && s_ready) $fatal(1,"early admission");
            if (consecutive && !m_valid) $fatal(1,"copy bubble");
            if (done_valid) begin
                if (sent!=nbytes || received!=nout || m_valid || done_bytes!==9'(nout) || done_status!==2'(status))
                    $fatal(1,"case=%0d frame=%0d expected=%0d/%0d got=%0d/%0d received=%0d",scenario,frame,nout,status,done_bytes,done_status,received);
            end
            if (m_valid && received<nout && sent+int'(s_valid && s_ready)<required_bytes[received])
                $fatal(1,"output before complete instruction");
            if (m_valid && (received>=nout || m_data!==expected[received]))
                $fatal(1,"case=%0d frame=%0d byte %0d",scenario,frame,received);
            hold_input=s_valid && !s_ready;
            hold_output=m_valid && !m_ready;
            hold_done=done_valid && !done_ready;
            held=m_data;
            if (s_valid && s_ready) sent++;
            if (m_valid && m_ready) received++;
            consecutive=fast && m_valid && received<nout && follow[received];
            if (scenario==21 && frame%2==0 && ticks==30+frame*5) begin reset(); return; end
            if (done_valid && done_ready) begin
                if (scenario==23) perf_cycles+=ticks;
                @(negedge clk);
                return;
            end
            @(negedge clk);
        end
        $fatal(1,"timeout %0d %0d",scenario,frame);
    endtask
    initial begin
        selected=-1; passed=0; perf_cycles=0;
        if ($value$plusargs("case=%d",selected) && (selected<0 || selected>=24)) $fatal(1,"case");
        for (scenario=0;scenario<24;scenario++) begin
            if (selected>=0 && selected!=scenario) continue;
            reset();
            for (frame=0;frame<16;frame++) begin
                seed=32'h65a799ed+scenario*173+frame;
                make_frame(); oracle(); drive();
            end
            s_valid=0; m_ready=1; done_ready=1;
            repeat(4) begin
                #2; if (m_valid || done_valid) $fatal(1,"extra output");
                @(negedge clk);
            end
            passed++;
        end
        $display("PASS %0d",passed);
        $display("PERF_CYCLES %0d",perf_cycles);
        $finish;
    end
    initial begin #50000000; $fatal(1,"watchdog"); end
endmodule
