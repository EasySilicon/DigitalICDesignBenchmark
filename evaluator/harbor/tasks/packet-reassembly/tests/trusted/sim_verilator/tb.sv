module tb;
    logic clk, rst_n, tick, s_valid, s_ready, s_open, s_end;
    logic [1:0] s_id, m_id, m_status, m_keep;
    logic [3:0] s_tag, s_keep, m_tag;
    logic [7:0] s_seq, m_crc;
    logic [31:0] s_data;
    logic m_valid, m_ready, m_last;
    logic [15:0] m_data;
    packet_reassembly dut(.*);
    initial clk=0;
    always #5 clk=~clk;
    int phase[4], origin[4], label_q[4], total[4], timer[4], result[4], bytes_q[4][16];
    int locked, start, sent, scenario, cycles, seen_status[4], count, selected, perf;
    int unsigned seed;
    function automatic int unsigned rnd();
        seed=seed*1664525+1013904223;
        return seed>>4;
    endfunction
    function automatic int crc_to(input int id, size);
        int c;
        c=0;
        for (int i=0;i<size;i++) begin
            for (int j=7;j>=0;j--) begin
                int feedback;
                feedback=(c>>7)^((bytes_q[id][i]>>j)&1);
                c=((2*c)&255)^(feedback*7);
            end
        end
        return c;
    endfunction
    task automatic restart();
        rst_n=0; tick=0; m_ready=0; s_valid=0;
        for (int i=0;i<4;i++) phase[i]=0;
        locked=-1; start=0; sent=0;
        #2;
        if (m_valid || s_ready) $fatal(1,"reset case=%d",scenario);
        @(negedge clk);
        rst_n=1;
    endtask
    task automatic cycle_step();
        int n, id, location, b, end_pos, remain, low, high, valid_bytes;
        bit bad, clash, advanced, complete, allow, releasing;
        #2;
        cycles++;
        id=int'(s_id);
        allow=!s_open || phase[id]==0;
        if (s_ready!==allow) $fatal(1,"case %d cycle %d input readiness",scenario,cycles);
        for (int k=0;k<4;k++)
            if (locked<0 && phase[(start+k)%4]==2) locked=(start+k)%4;
        if (m_valid!==(locked>=0)) $fatal(1,"case %d cycle %d m_valid",scenario,cycles);
        releasing=0;
        if (locked>=0) begin
            n=locked;
            remain=result[n]==0 ? total[n]-sent : 0;
            valid_bytes=remain>2 ? 2 : remain;
            low=remain>0 ? bytes_q[n][sent] : 0;
            high=remain>1 ? bytes_q[n][sent+1] : 0;
            if (m_id!==2'(n) || m_status!==2'(result[n]) || m_tag!==4'(label_q[n]) ||
                m_data!==16'(low+high*256) || m_keep!==2'((1<<valid_bytes)-1) ||
                m_last!==(remain<=2) || m_crc!==8'(crc_to(n,sent+valid_bytes)))
                $fatal(1,"case %d cycle %d expected id %d status %d at byte %d got id %d status %d data %h crc %h",scenario,cycles,n,result[n],sent,m_id,m_status,m_data,m_crc);
            if (m_ready) begin
                sent+=valid_bytes;
                if (remain<=2) begin
                    releasing=1;
                    seen_status[result[n]]++;
                end
            end
        end
        for (int i=0;i<4;i++) if (phase[i]==1) begin
            advanced=0;
            if (s_valid && !s_open && id==i && int'(s_tag)==label_q[i]) begin
                bad=s_keep==0; clash=0; end_pos=-1;
                for (int lane=0;lane<4;lane++) if (s_keep[lane]) begin
                    location=(256+int'(s_seq)+lane-origin[i])%256;
                    b=int'(s_data[8*lane+:8]);
                    end_pos=location+1;
                    if (location>15) bad=1;
                    else if (bytes_q[i][location]<0) begin
                        bytes_q[i][location]=b;
                        advanced=1;
                    end else if (bytes_q[i][location]!=b) clash=1;
                end
                if (s_end) begin
                    if (total[i]==0) advanced=1;
                    else if (total[i]!=end_pos) bad=1;
                    total[i]=end_pos;
                end
                complete=total[i]>0;
                for (int j=0;j<16;j++) begin
                    if (j<total[i] && bytes_q[i][j]<0) complete=0;
                    if (total[i]!=0 && j>=total[i] && bytes_q[i][j]>=0) bad=1;
                end
                if (bad || clash || complete) begin
                    result[i]=bad ? 1 : (clash ? 2 : 0);
                    phase[i]=2;
                end
            end
            if (advanced) timer[i]=0;
            else if (tick && phase[i]==1) begin
                timer[i]++;
                if (timer[i]==8) begin phase[i]=2; result[i]=3; end
            end
        end
        if (s_valid && s_open && allow) begin
            phase[id]=1; origin[id]=int'(s_seq); label_q[id]=int'(s_tag);
            total[id]=0; timer[id]=0;
            for (int j=0;j<16;j++) bytes_q[id][j]=-1;
        end
        if (releasing) begin
            phase[locked]=0; start=(locked+1)%4; locked=-1; sent=0;
        end
        @(negedge clk);
    endtask
    task automatic send_cmd(input bit opening, input int id, tag, seqnum, data, keep, input bit fin, advance, ready);
        s_valid=1; s_open=opening; s_id=2'(id); s_tag=4'(tag);
        s_seq=8'(seqnum); s_data=data; s_keep=4'(keep); s_end=fin;
        tick=advance; m_ready=ready;
        cycle_step();
    endtask
    task automatic idle(input int times, input bit pulse, ready);
        s_valid=0; tick=pulse; m_ready=ready;
        repeat(times) cycle_step();
    endtask
    task automatic run_case();
        bit blocked;
        int addr, id, lane_pos, key, fault;
        restart(); cycles=0; seed=32'h31fed6cb+scenario*251;
        for (int i=0;i<4;i++) seen_status[i]=0;
        if (scenario<4) begin
            for (int l=1;l<=16;l++) begin
                id=(l+scenario)%4; addr=255-(scenario%8); key=(l*5)%16;
                send_cmd(1,id,key,addr,0,0,1,1,0);
                send_cmd(0,id,key+1,addr,0,0,0,1,1);
                for (int j=l-1;j>=0;j--) begin
                    lane_pos=(j+scenario)%4;
                    send_cmd(0,id,key,addr+j-lane_pos,((j+1)*227&255)<<(lane_pos*8),1<<lane_pos,j==l-1,1,1);
                end
                idle(3,1,0); idle(9,0,1);
            end
            if (seen_status[0]!=16) $fatal(1,"packet lengths");
            return;
        end
        if (scenario==4) begin
            // Lock ID 3 while other IDs seal. The final deadline is shared.
            restart();
            for (int i=0;i<4;i++) send_cmd(1,i,i,253,0,0,0,0,0);
            send_cmd(0,3,3,253,32'hff000181,15,1,0,0);
            send_cmd(0,0,0,253,32'h45342112,15,0,0,0);
            send_cmd(0,1,1,253,32'h00012233,7,0,0,0);
            idle(7,1,0);
            send_cmd(0,0,0,253,32'h45342112,15,1,1,0);
            idle(24,1,1);
            if (seen_status[0]!=2 || seen_status[3]!=2) $fatal(1,"shared deadline");
            return;
        end
        if (scenario==5) begin
            // All four finish simultaneously. A blocked open must wait through release.
            for (int i=0;i<4;i++) send_cmd(1,i,i,10,0,0,0,0,0);
            idle(8,1,1);
            repeat(5) send_cmd(1,3,11,0,0,0,0,1,1);
            send_cmd(0,3,3,0,42,1,1,0,1);
            send_cmd(0,3,11,0,83,1,1,0,1);
            idle(4,0,1);
            if (seen_status[3]!=4 || seen_status[0]!=1) $fatal(1,"reuse");
            return;
        end
        if (scenario==6) begin
            // Fill the entire window before declaring a length, with sparse overlaps.
            for (int i=0;i<4;i++) send_cmd(1,i,i,249,0,0,0,0,0);
            for (int j=3;j>=0;j--) begin
                for (int i=0;i<4;i++) begin
                    send_cmd(0,i,i,249+j*4,32'hfedeae89+i,10,0,0,0);
                    send_cmd(0,i,i,249+j*4,32'hfedeae89+i,7,0,0,0);
                end
            end
            idle(5,1,1);
            for (int i=3;i>=0;i--) send_cmd(0,i,i,5,32'hfedeae89+i,8,1,0,0);
            repeat(40) begin idle(1,0,0); idle(1,1,1); end
            if (seen_status[0]!=4) $fatal(1,"late length");
            return;
        end
        if (scenario<15) begin
            fault=scenario-7;
            send_cmd(1,1,3,252,0,0,0,1,0);
            send_cmd(0,1,3,254,32'h88776655,15,fault==3,0,1);
            idle(7,1,1);
            case(fault)
                0: send_cmd(0,1,3,253,32'h88770000,15,0,1,1);
                1: send_cmd(0,1,3,254,32'h88776655,15,0,1,1);
                2: send_cmd(0,1,3,254,32'h88776655,3,1,1,1);
                3: send_cmd(0,1,3,2,0,1,1,1,1);
                4: send_cmd(0,1,3,251,0,15,1,1,1);
                5: send_cmd(0,1,3,254,0,0,1,1,1);
                6: send_cmd(0,1,3,11,0,3,0,1,1);
                7: send_cmd(0,1,3,253,32'h77665511,15,0,1,1);
            endcase
            idle(12,1,1);
            if (phase[1]!=0) $fatal(1,"failed recovery");
            return;
        end
        if (scenario==15) begin
            // Reset a partially drained packet while other IDs are live.
            send_cmd(1,2,0,0,0,0,0,0,0);
            send_cmd(1,1,0,0,0,0,0,0,0);
            send_cmd(0,2,0,0,32'h32107654,15,1,0,0);
            idle(1,0,1); idle(1,0,0); restart();
            idle(16,1,1);
            send_cmd(1,2,0,0,0,0,0,0,0);
            send_cmd(0,2,0,0,32'h00112233,7,1,0,1);
            idle(4,1,1);
            if (seen_status[0]!=1) $fatal(1,"reset recovery");
            return;
        end
        blocked=0;
        for (int t=0;t<1600;t++) begin
            if (t==512 && scenario%2==0) begin restart(); blocked=0; end
            if (t==576) begin restart(); blocked=0; cycles=0; end
            if (!blocked) begin
                id=int'(rnd()%4);
                s_valid=t>=576 || rnd()%6!=0;
                s_open=phase[id]==0 || rnd()%17==0;
                s_id=2'(id); s_tag=4'(s_open || rnd()%8==0 ? rnd() : label_q[id]);
                s_seq=8'(s_open ? rnd() : origin[id]+rnd()%((scenario%3==1)?5:16));
                s_keep=4'(rnd()); s_end=rnd()%3==0; s_data=rnd();
                if (scenario%4==1 && !s_open) s_data=0;
                if (!s_open && rnd()%7==0) begin
                    s_seq=8'(origin[id]); s_keep=15; s_end=1;
                end
            end
            tick=rnd()%4!=0;
            m_ready=t%32>=6 && rnd()%3!=0;
            blocked=s_valid && s_open && phase[s_id]!=0;
            cycle_step();
        end
        if (scenario==19) perf=cycles;
        while (blocked) begin
            tick=1; m_ready=1; blocked=phase[s_id]!=0; cycle_step();
        end
        idle(44,1,1);
        for (int i=0;i<4;i++)
            begin
                if (phase[i]!=0) $fatal(1,"drain");
                // Case 17 uses identical data for every overlap.
                if (!(scenario==17 && i==2) && seen_status[i]==0) $fatal(1,"missing status %d", i);
            end
    endtask
    initial begin
        selected=-1;
        if ($value$plusargs("case=%d", selected) && (selected<0 || selected>=20)) $fatal(1,"selector");
        for (scenario=0;scenario<20;scenario++) begin
            if (selected>=0 && selected!=scenario) continue;
            run_case(); count++;
        end
        $display("PASS %0d",count);
        $display("PERF_CYCLES %0d",perf);
        $finish;
    end
    initial begin #5000000; $fatal(1,"timeout"); end
endmodule
