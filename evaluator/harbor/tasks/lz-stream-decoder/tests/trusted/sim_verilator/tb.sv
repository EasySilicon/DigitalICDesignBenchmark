`timescale 1ns/1ps
module tb;
    logic clk=0;
    always #5 clk=~clk;
    logic rst_n;
    logic s_valid,s_ready,s_last,m_valid,m_ready,done_valid,done_ready;
    logic [7:0] s_data,m_data;
    logic [1:0] done_status;
    logic [10:0] done_bytes;
    lz_stream_decoder dut(.*);

    byte unsigned tx[$], expected[$];
    logic [1:0] expected_status;
    int ticks, scenarios, performance_cycles;
    logic [31:0] rng;

    function automatic logic [31:0] random_word();
        rng ^= rng << 13;
        rng ^= rng >> 17;
        rng ^= rng << 5;
        return rng;
    endfunction

    task automatic reset_dut();
        rst_n=0;
        s_valid=0;
        s_last=0;
        s_data=0;
        m_ready=0;
        done_ready=0;
        #2;
        if ({s_ready,m_valid,done_valid}!='0) $fatal(1,"active interface during reset");
        repeat (2) @(posedge clk);
        @(negedge clk);
        rst_n=1;
    endtask

    task automatic next_tick();
        @(posedge clk);
        @(negedge clk);
        ticks++;
    endtask

    task automatic literal(input int length, input int base);
        tx.push_back(8'(length-1));
        for (int i=0;i<length;i++)
            tx.push_back(8'(base+3*i));
    endtask

    task automatic backref(input int length, input int distance);
        tx.push_back(8'(64+length-3));
        tx.push_back(8'(distance));
    endtask

    task automatic repeat_value(input int length, input int value);
        tx.push_back(8'(128+length-3));
        tx.push_back(8'(value));
    endtask

    task automatic terminate_frame();
        tx.push_back(8'hc0);
    endtask

    // This reference retains the entire logical frame, so its indexing and
    // lifetime are independent of any DUT's circular dictionary or buffering.
    task automatic build_expected();
        int i, operand, op, length;
        expected.delete();
        expected_status=2;
        i=0;
        while (i<tx.size()) begin
            op=int'(tx[i]);
            i++;
            if (op>=192) begin
                expected_status=(op==192 && i==tx.size()) ? 0 : 1;
                return;
            end
            if (op<64) begin
                length=op+1;
                for (int n=0;n<length && i<tx.size();n++) begin
                    if (expected.size()==1024) begin
                        expected_status=3;
                        return;
                    end
                    expected.push_back(tx[i]);
                    i++;
                end
            end else begin
                if (i==tx.size()) return;
                operand=int'(tx[i]);
                i++;
                if (op<128 && (operand<1 || operand>64 || operand>expected.size())) begin
                    expected_status=1;
                    return;
                end
                length=(op % 64)+3;
                for (int n=0;n<length;n++) begin
                    if (expected.size()==1024) begin
                        expected_status=3;
                        return;
                    end
                    if (op<128)
                        expected.push_back(expected[expected.size()-operand]);
                    else
                        expected.push_back(8'(operand));
                end
            end
        end
    endtask

    task automatic run_frame(input bit stalls, input bit check_next=0,
                             input int copy_operand=-1, input int copy_start=-1,
                             input int copy_count=0);
        int in_idx,out_idx, offered_tick, prior_copy;
        bit out_held, done_held, keep_input, in_done, keep_next;
        byte unsigned held_data;
        logic [1:0] held_status;
        logic [10:0] held_bytes;
        build_expected();
        in_idx=0;
        out_idx=0;
        out_held=0;
        done_held=0;
        keep_input=0;
        keep_next=0;
        offered_tick=-1;
        prior_copy=-1;
        held_data=0;
        held_status=0;
        held_bytes=0;
        for (int c=0;c<18000;c++) begin
            s_valid=0;
            s_last=0;
            s_data=0;
            if (in_idx<tx.size()) begin
                s_valid=keep_input || !stalls || random_word()%5!=0;
                s_last=in_idx==tx.size()-1;
                s_data=tx[in_idx];
            end else if (check_next) begin
                s_valid=1;
                s_last=1;
                s_data=8'hc0;
                keep_next=1;
            end
            m_ready=!stalls || (random_word()%4!=0 && c%37>=5);
            done_ready=!stalls || (c%17==16);
            #2;
            if (out_held && (!m_valid || m_data!==held_data)) $fatal(1,"data changed under backpressure");
            if (done_held && (!done_valid || done_status!==held_status || done_bytes!==held_bytes))
                $fatal(1,"completion changed under backpressure");
            if (keep_next && s_ready) $fatal(1,"accepted a new frame before completion");
            // done cannot overlap the final data or input transfer.
            if (done_valid && (in_idx!=tx.size() || out_idx!=expected.size() ||
                               done_status!==expected_status || done_bytes!==11'(expected.size())))
                $fatal(1,"bad completion, output %0d/%0d status %0d expected %0d",
                    out_idx,expected.size(),done_status,expected_status);
            in_done=done_valid && done_ready;
            if (s_valid && s_ready) begin
                if (in_idx==copy_operand) offered_tick=c;
                in_idx++;
            end
            if (m_valid && m_ready) begin
                if (out_idx>=expected.size() || m_data!==expected[out_idx])
                    $fatal(1,"bad output at index %0d of %0d",out_idx,expected.size());
                if (copy_start>=0 && out_idx>=copy_start && out_idx<copy_start+copy_count) begin
                    if (out_idx==copy_start) begin
                        if (offered_tick<0 || c-offered_tick>8) $fatal(1,"copy startup exceeded eight cycles");
                    end else if (c-prior_copy!=1) $fatal(1,"copy has a gap while sink is ready");
                    prior_copy=c;
                end
                out_idx++;
            end
            keep_input=s_valid&&!s_ready;
            out_held=m_valid&&!m_ready;
            done_held=done_valid&&!done_ready;
            held_data=m_data;
            held_status=done_status;
            held_bytes=done_bytes;
            next_tick();
            if (in_done) begin
                if (keep_next) begin
                    // The held C0 starts the next frame now that the old
                    // completion has transferred. Retain it through stalls.
                    m_ready=1;
                    done_ready=1;
                    for (int d=0;d<200;d++) begin
                        #2;
                        if (m_valid) $fatal(1,"old output escaped into empty next frame");
                        if (s_valid && s_ready) begin
                            next_tick();
                            s_valid=0;
                            s_last=0;
                        end else if (done_valid) begin
                            if (s_valid || done_status!=0 || done_bytes!=0)
                                $fatal(1,"empty next frame did not complete cleanly");
                            next_tick();
                            return;
                        end else next_tick();
                    end
                    $fatal(1,"new frame stalled after old completion");
                end
                s_valid=0;
                s_last=0;
                return;
            end
        end
        $fatal(1,"frame timeout");
    endtask

    task automatic mark_case();
        scenarios++;
        tx.delete();
    endtask

    initial begin
        rst_n=1; #1; // create a falling edge before first clock
        reset_dut();
        rng=32'h653abf01;
        terminate_frame();
        run_frame(1,1);
        mark_case();

        literal(1,194);
        backref(66,1);
        terminate_frame();
        run_frame(0,0,3,1,66);
        mark_case();

        literal(64,23);
        backref(66,64);
        backref(66,63);
        backref(50,33);
        terminate_frame();
        run_frame(0,0,66,64,66);
        mark_case();

        literal(63,16);
        literal(4,197);
        backref(66,2);
        repeat_value(66,254);
        backref(45,64);
        terminate_frame();
        run_frame(1,1);
        mark_case();

        // Missing literal bytes keep the earlier accepted prefix.
        tx.push_back(8'h03);
        tx.push_back(8'h12);
        tx.push_back(8'h34);
        run_frame(1);
        mark_case();

        // A complete match operand can be the frame's truncated end.
        literal(8,0);
        backref(41,3);
        run_frame(1);
        mark_case();

        literal(2,1);
        tx.push_back(8'h40);
        run_frame(1);
        mark_case();

        repeat_value(60,12);
        run_frame(1);
        mark_case();

        literal(10,5);
        backref(8,11);
        repeat_value(41,0);
        terminate_frame();
        run_frame(1);
        mark_case();

        literal(6,233);
        backref(9,0);
        run_frame(1);
        mark_case();

        literal(3,1);
        terminate_frame();
        tx.push_back(8'hff);
        terminate_frame();
        run_frame(1,1);
        mark_case();

        tx.push_back(8'he7);
        tx.push_back(8'hcc);
        run_frame(1);
        mark_case();

        for (int i=0;i<16;i++) repeat_value(64,i);
        terminate_frame();
        run_frame(1);
        mark_case();

        for (int i=0;i<16;i++) repeat_value(64,i);
        repeat_value(29,11);
        terminate_frame();
        run_frame(1,1);
        mark_case();

        for (int i=0;i<16;i++) repeat_value(64,i);
        literal(7,14);
        run_frame(1);
        mark_case();

        // Cancellation under backpressure. No input progress is required.
        begin
            int sent;
            bit held, fire;
            sent=0; held=0; m_ready=0; done_ready=0;
            repeat (16) begin
                s_valid=(sent<2); s_last=(sent==1);
                s_data=(sent==1)?8'h16:8'h00;
                #2;
                if (held && !m_valid) $fatal(1,"dropped stalled output");
                if (m_valid && (sent==0 || m_data!=8'h16)) $fatal(1,"bad stalled literal");
                if (done_valid) $fatal(1,"premature completion");
                held=m_valid;
                fire=s_ready && s_valid;
                next_tick();
                if (fire) sent++;
            end
        end
        reset_dut();
        backref(4,1);
        terminate_frame();
        run_frame(1);
        mark_case();

        for (int seed=1;seed<=18;seed++) begin
            int produced,length,op,distance,datum;
            rng=32'h9f51fbd1 ^ (32'h91748b49*seed);
            length=1+int'(random_word()%64);
            datum=int'(random_word()%256);
            literal(length,datum);
            produced=length;
            for (int k=0;k<22 && produced<878;k++) begin
                length=1+int'(random_word()%64);
                op=int'(random_word()%3);
                if (op==0) begin
                    datum=int'(random_word()%256);
                    literal(length,datum);
                end else if (op==1) begin
                    length=length+2;
                    distance=1+int'(random_word()%((produced<64)?32'(produced):32'd64));
                    backref(length,distance);
                end else begin
                    length=length+2;
                    datum=int'(random_word()%256);
                    repeat_value(length,datum);
                end
                produced+=length;
            end
            if (seed%3==0) begin
                tx.push_back(8'hff);
                tx.push_back(8'h1c);
                terminate_frame();
            end else if (seed%3==1) begin
                terminate_frame();
            end
            run_frame(1);
            mark_case();
        end

        performance_cycles=ticks;
        for (int f=0;f<8;f++) begin
            literal(64,13+f);
            for (int k=0;k<7;k++) begin
                backref(64,64-k);
                repeat_value(64,7*k+f);
            end
            terminate_frame();
            run_frame(0);
            tx.delete();
        end
        performance_cycles=ticks-performance_cycles;
        scenarios++;
        $display("PASS %0d",scenarios);
        $display("PERF_CYCLES %0d",performance_cycles);
        $finish;
    end
    initial begin #2500000; $fatal(1,"timeout"); end
endmodule
