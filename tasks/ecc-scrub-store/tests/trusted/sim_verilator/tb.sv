`timescale 1ns/1ps
module tb;
    logic clk=0;
    always #5 clk=~clk;
    logic rst_n;
    logic [1:0] req_valid, req_ready, rsp_valid, rsp_ready;
    logic [3:0] req_op, rsp_status;
    logic [11:0] req_addr;
    logic [63:0] req_wdata, rsp_rdata;
    logic [77:0] req_flip;
    logic [15:0] req_tag, rsp_tag;
    logic scrub_enable, scrub_step;
    logic [5:0] scrub_addr;
    logic [1:0] scrub_status;
    ecc_scrub_store dut(.*);

    // Reference stores wire-format codewords and calculates syndrome by XOR of
    // all set-bit positions, independently of the candidate's implementation.
    logic [38:0] raw[0:63];
    int preferred[0:1];
    int cursor;
    bit pending[0:1], stalled[0:1];
    int age[0:1];
    logic [1:0] resp_code[0:1];
    logic [31:0] resp_data[0:1];
    logic [7:0] resp_id[0:1];
    logic [1:0] last_grant;
    int ticks, scenarios, performance_cycles;
    logic [31:0] rng;

    function automatic logic [31:0] random_word();
        rng ^= rng << 13;
        rng ^= rng >> 17;
        rng ^= rng << 5;
        return rng;
    endfunction

    function automatic int syndrome(input logic [38:0] code);
        int value;
        value=0;
        for (int i=0; i<38; i++)
            if (code[i]) value ^= i+1;
        return value;
    endfunction

    function automatic logic [38:0] make_code(input logic [31:0] data);
        logic [38:0] code;
        int j,s;
        code='0;
        j=0;
        for (int i=1; i<=38; i++) begin
            if (!(i inside {1,2,4,8,16,32})) begin
                code[i-1]=data[j];
                j++;
            end
        end
        s=syndrome(code);
        for (int parity=0; parity<6; parity++)
            code[(1<<parity)-1]=1'(s>>parity);
        code[38]=^code[37:0];
        return code;
    endfunction

    function automatic logic [1:0] classify(input logic [38:0] code);
        int s;
        s=syndrome(code);
        if (!(^code) && s==0) return 0;
        if ((^code) && s<=38) return 1;
        return 2;
    endfunction

    function automatic logic [38:0] corrected(input logic [38:0] code);
        int index;
        index=syndrome(code);
        if (index==0) index=39;
        return code ^ (39'd1 << (index-1));
    endfunction

    function automatic logic [31:0] payload(input logic [38:0] code);
        logic [31:0] result;
        int j;
        j=0;
        result='0;
        for (int i=1; i<=38; i++) begin
            if (!(i inside {1,2,4,8,16,32})) begin
                result[j]=code[i-1];
                j++;
            end
        end
        return result;
    endfunction

    task automatic model_reset();
        rst_n=0;
        req_valid='0;
        req_op='0;
        req_addr='0;
        req_wdata='0;
        req_flip='0;
        req_tag='0;
        rsp_ready='0;
        scrub_enable=1;
        cursor=0;
        for (int b=0;b<2;b++) begin
            preferred[b]=0;
            pending[b]=0;
            stalled[b]=0;
            age[b]=0;
        end
        for (int addr=0;addr<64;addr++) raw[addr]='0;
        #2;
        if ({req_ready,rsp_valid,scrub_step}!='0)
            $fatal(1,"active interface during reset");
        repeat (2) @(posedge clk);
        @(negedge clk);
        rst_n=1;
        scrub_enable=0;
    endtask

    // Called after a negedge; drive for the following posedge and return on
    // next negedge. Compare transactions before computing any reference writes.
    task automatic cycle(input logic [1:0] ready, input bit enable_scrub);
        logic [1:0] can_take, grant;
        int bank[0:1];
        int winner, adr;
        logic [1:0] code;
        logic [38:0] word;
        bit scrub, w0,w1;
        rsp_ready=ready;
        scrub_enable=enable_scrub;
        #2;
        grant='0;
        for (int i=0; i<2; i++) begin
            if (rsp_valid[i]) begin
                if (!pending[i] || rsp_status[2*i+:2]!==resp_code[i] ||
                    rsp_rdata[32*i+:32]!==resp_data[i] || rsp_tag[8*i+:8]!==resp_id[i])
                    $fatal(1,"unexpected response at tick %0d port %0d",ticks,i);
            end else if (stalled[i] || (pending[i] && age[i]>=5)) begin
                $fatal(1,"response dropped under backpressure or exceeded five cycles");
            end
            can_take[i]=!pending[i] || (rsp_valid[i] && ready[i]);
            bank[i]=int'(req_addr[i*6]);
        end
        for (int b=0; b<2; b++) begin
            w0=req_valid[0]&&can_take[0]&&bank[0]==b;
            w1=req_valid[1]&&can_take[1]&&bank[1]==b;
            winner=w0&&w1 ? preferred[b] : (w1 ? 1 : 0);
            if (w0||w1) grant[winner]=1;
        end
        if ((req_valid & req_ready)!==grant)
            $fatal(1,"wrong bank arbitration or acceptance under a stalled response at cycle %0d",ticks);
        scrub=enable_scrub && !((grant[0] && bank[0]==(cursor%2)) ||
                                (grant[1] && bank[1]==(cursor%2)));
        if (scrub_step!==scrub || scrub_addr!==6'(cursor))
            $fatal(1,"wrong scrub collision priority or cursor at cycle %0d",ticks);
        if (scrub) begin
            code=classify(raw[cursor]);
            if (scrub_status!==code) $fatal(1,"wrong scrub classification at addr %0d",cursor);
            if (code==1) raw[cursor]=corrected(raw[cursor]);
            cursor=(cursor+1)%64;
        end
        for (int i=0; i<2; i++) begin
            stalled[i]=rsp_valid[i] && !ready[i];
            if (pending[i]) age[i]++;
            if (rsp_valid[i] && ready[i]) pending[i]=0;
            if (grant[i]) begin
                pending[i]=1;
                age[i]=1;
                adr=int'(req_addr[6*i+:6]);
                preferred[bank[i]]=1-i;
                resp_id[i]=req_tag[8*i+:8];
                resp_code[i]=0;
                resp_data[i]=0;
                case (req_op[2*i+:2])
                    0: begin
                        word=raw[adr];
                        code=classify(word);
                        resp_code[i]=code;
                        if (code==0) resp_data[i]=payload(word);
                        if (code==1) resp_data[i]=payload(corrected(word));
                    end
                    1: raw[adr]=make_code(req_wdata[32*i+:32]);
                    2: raw[adr] ^= req_flip[39*i+:39];
                    3: resp_code[i]=3;
                endcase
            end
        end
        last_grant=grant;
        ticks++;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic drive(input int i, input int op, input int addr,
                         input logic [31:0] data, input logic [38:0] flip);
        req_valid[i]=1;
        req_op[2*i+:2]=2'(op);
        req_addr[6*i+:6]=6'(addr);
        req_wdata[32*i+:32]=data;
        req_flip[39*i+:39]=flip;
        req_tag[8*i+:8]=8'(ticks + 137*i);
    endtask

    task automatic solo(input int i, input int op, input int addr,
                        input logic [31:0] data, input logic [38:0] flip,
                        input bit enable_scrub=0);
        drive(i,op,addr,data,flip);
        do cycle(2'b11,enable_scrub); while (!last_grant[i]);
        req_valid[i]=0;
    endtask

    task automatic idle(input int n, input bit enable_scrub=0);
        req_valid=0;
        repeat (n) cycle(2'b11,enable_scrub);
        if (pending[0] || pending[1]) $fatal(1,"outstanding response after drain");
    endtask

    initial begin
        clk=0;
        model_reset();
        // Read reset defaults and independently exercise all 39 encoded bits.
        for (int bitpos=0; bitpos<39; bitpos++) begin
            solo(bitpos%2,1,bitpos,32'ha1b2c3d4 ^ (32'h12345678*bitpos),0);
            solo(1-(bitpos%2),2,bitpos,0,39'd1<<bitpos);
            solo(bitpos%2,0,bitpos,0,0);
            solo(1-(bitpos%2),0,bitpos,0,0);
        end
        solo(0,0,63,0,0);
        idle(6);
        scenarios++;

        model_reset();
        // Exhaust pair faults, including pairs containing the overall bit.
        for (int a=0; a<39; a++) begin
            for (int b=a+1;b<39;b++) begin
                solo(0,1,31,32'h8a19503c,0);
                solo(1,2,31,0,(39'd1<<a)|(39'd1<<b));
                solo(0,0,31,0,0);
            end
        end
        idle(6);
        scenarios++;

        model_reset();
        solo(0,1,0,32'h13579bdf,0);
        solo(1,2,0,0,39'd16);
        idle(6);
        // The collision changes the raw codeword before the first scrub.
        solo(0,2,0,0,39'd128,1);
        idle(6,1);
        solo(1,0,0,0,0);
        solo(0,2,0,0,39'd128);
        idle(65,1);
        solo(1,0,0,0,0);
        // New writes win over a pre-existing corrected codeword.
        model_reset();
        solo(1,2,0,0,39'd4);
        idle(6);
        solo(0,1,0,32'habcdefc1,0,1);
        idle(64,1);
        solo(1,0,0,0,0);
        idle(6);
        scenarios++;

        model_reset();
        for (int i=0;i<20;i++) begin
            drive(0,1,2*(i%32),32'(i),0);
            drive(1,3,2*(i%32),0,0);
            while (req_valid!=0) begin
                cycle(2'b11,1);
                req_valid &= ~last_grant;
            end
        end
        idle(6);
        scenarios++;

        // Inject into an uninitialized word, build an uncorrectable codeword,
        // reset during a held response, and return to clean zeros.
        model_reset();
        solo(0,2,15,0,(39'd1<<38)|39'd1);
        solo(1,0,15,0,0);
        repeat(3) cycle(2'b01,1);
        model_reset();
        solo(0,0,15,0,0);
        idle(6);
        scenarios++;

        for (int seed=1; seed<=14; seed++) begin
            model_reset();
            rng=32'hf13a0751 ^ (32'hab19483*seed);
            for (int c=0;c<504;c++) begin
                for (int i=0;i<2;i++) begin
                    if (!req_valid[i] && random_word()%6!=0)
                        drive(i,int'(random_word()%4),int'(random_word()%64),
                              random_word(),39'd1 << (random_word()%39));
                end
                cycle(2'(random_word()), random_word()%5!=0);
                req_valid &= ~last_grant;
            end
            while (req_valid!=0) begin
                cycle(2'b11,1);
                req_valid &= ~last_grant;
            end
            idle(65,1);
            for (int a=0; a<64; a++) solo(a%2,0,a,0,0);
            idle(6);
            scenarios++;
        end

        model_reset();
        performance_cycles=ticks;
        for (int i=0;i<256;i++) begin
            drive(0,i<64 ? 1 : 0,2*(i%32),32'h92581f46^32'(i),0);
            drive(1,i<64 ? 1 : 0,2*(i%32)+1,32'h4f511329^32'(i),0);
            while (req_valid!=0) begin
                cycle(2'b11,1);
                req_valid &= ~last_grant;
            end
        end
        while (pending[0] || pending[1]) cycle(2'b11,1);
        performance_cycles=ticks-performance_cycles;
        scenarios++;
        $display("PASS %0d",scenarios);
        $display("PERF_CYCLES %0d",performance_cycles);
        $finish;
    end
    initial begin #1000000; $fatal(1,"timeout"); end
endmodule
