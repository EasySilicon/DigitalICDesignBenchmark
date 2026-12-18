module tb;
    logic clk=0, rst_n, cmd_valid, cmd_ready, rsp_ready, rsp_valid;
    logic [2:0] cmd_op, rsp_status;
    logic [7:0] cmd_tag,cmd_data,cmd_mask,cmd_expect,rsp_tag,rsp_data;
    logic [3:0] cmd_src,cmd_dst,cmd_arg;
    logic [1:0] rsp_depth;
    logic [15:0] rsp_dirty;
    transactional_store dut(.*);
    always #5 clk = !clk;
    typedef struct packed {
        logic [2:0] op;
        logic [3:0] dst,src,arg;
        logic [7:0] data,mask,cmp;
    } request;
    request queue[$], q;
    logic [7:0] mem[0:3][0:15], before_copy[0:15];
    bit modified[0:3][0:15], pending;
    int d, selected=-1, passed=0, cycles=0;
    logic [7:0] tag, value;
    logic [2:0] code;
    logic [15:0] dirty;
    logic [31:0] seed;
    function automatic logic [31:0] draw();
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        return seed;
    endfunction
    task automatic add(input int op, dst=0, src=0, arg=0, data=0, mask=255, cmp=0);
        request item;
        item = {op[2:0],dst[3:0],src[3:0],arg[3:0],data[7:0],mask[7:0],cmp[7:0]};
        queue.push_back(item);
    endtask
    task automatic audit(input int levels=0);
        for (int l=0;l<=levels;l++)
            for (int j=0;j<16;j++) add(0,j,0,l);
    endtask
    task automatic generate_case(input int s);
        audit();
        for (int j=0;j<16;j++) add(1,j,0,0,draw());
        case(s)
            0: for(int i=0;i<256;i++) add(1,i,0,0,draw(),i);
            1: begin
                add(1,3,0,0,170); add(2,3,0,0,85,15,10); add(2,3,0,0,0,240,5);
            end
            2,3,4: for(int j=0;j<16;j++) begin
                add(3,j,j+s-3,8,0,s==4?85:255); audit();
            end
            5: begin
                for(int i=0;i<4;i++) begin add(4); add(1,0,0,0,i); end
                audit(4); repeat(4) add(5);
            end
            6,7,8: begin
                for(int i=0;i<3;i++) begin add(4); add(1,i,0,0,i); end
                add(6,0,0,s-5); audit(3); repeat(3) add(6,0,0,1);
            end
            9: begin
                add(4); add(3,13,13,8); add(1,9); add(1,13); add(3,14,7,8); add(5);
            end
            10: begin
                add(4); add(3,0,3,8); add(4); add(1,8); add(5); audit(2);
                add(6,0,0,1); add(5);
            end
            11: begin
                add(4); add(3,14,5,7); add(4); add(3,15,2,7); add(5); audit(1); add(5);
            end
            12: begin
                add(4); add(3,0,0,8); add(2,9,0,0,42,255,0); add(3,8,4,8,0,0);
                add(2,9,0,0,5,0); add(5);
            end
            13: for(int i=0;i<16;i++) begin
                add(7); add(5); add(6,0,0,i); add(3,15,3,i); add(0,0,0,i);
            end
            default: begin
                repeat(1800) begin
                    int x,y;
                    x=draw(); y=draw();
                    add(x,x>>3,x>>7,(x&7)==6 ? 1+(y&3) : ((x>>11)&15),x>>15,y,y>>8);
                end
            end
        endcase
        audit(3);
        repeat(3) begin add(6,0,0,1); audit(); end
    endtask
    task automatic clear_model();
        pending=0; d=0;
        for(int j=0;j<16;j++) begin mem[0][j]=0; modified[0][j]=0; end
    endtask
    task automatic execute_command();
        int n, hits, count, addr;
        logic [7:0] old_val, incoming;
        old_val=mem[d][q.dst]; tag=cmd_tag; value=0; code=0;
        n=int'(q.arg);
        case(q.op)
            0: if(n>d) code=2; else value=mem[d-n][q.dst];
            1,2,3: begin
                if(q.op==2 && (old_val & q.mask)!=(q.cmp & q.mask)) begin
                    code=4; value=old_val;
                end else if(q.op==3 && (n<1 || n>8)) code=3;
                else begin
                    count=q.op==3 ? n : 1;
                    hits=0;
                    for(int i=0;i<16;i++) begin
                        before_copy[i]=mem[d][i];
                        if(modified[d][i]) hits++;
                    end
                    for(int i=0;i<count;i++)
                        if(q.mask!=0 && !modified[d][(int'(q.dst)+i)%16]) hits++;
                    if(d>0 && hits>8) code=5;
                    else begin
                        value=old_val;
                        for(int i=0;i<count;i++) begin
                            addr=(int'(q.dst)+i)%16;
                            incoming=q.op==3 ? before_copy[(int'(q.src)+i)%16] : q.data;
                            for(int b=0;b<8;b++) if(q.mask[b]) begin
                                mem[d][addr][b]=incoming[b];
                                if(d>0) modified[d][addr]=1;
                            end
                        end
                    end
                end
            end
            4: if(d==3) code=2; else begin
                for(int j=0;j<16;j++) begin mem[d+1][j]=mem[d][j]; modified[d+1][j]=0; end
                d++;
            end
            5: if(d==0) code=2; else begin
                hits=0;
                for(int j=0;j<16;j++) if(modified[d][j] || modified[d-1][j]) hits++;
                if(d>1 && hits>8) code=5;
                else begin
                    for(int j=0;j<16;j++) if(modified[d][j]) begin
                        mem[d-1][j]=mem[d][j];
                        if(d>1) modified[d-1][j]=1;
                    end
                    d--;
                end
            end
            6: if(n==0 || n>d) code=2; else d-=n;
            default: code=1;
        endcase
        for(int j=0;j<16;j++) dirty[j]=modified[d][j];
    endtask
    initial begin
        int tick,index;
        bit hold_cmd;
        if($value$plusargs("case=%d",selected) && (selected<0 || selected>19)) $fatal;
        for(int s=0;s<20;s++) if(selected<0 || selected==s) begin
            seed=32'h354a9723+s;
            generate_case(s);
            clear_model();
            tick=0; index=0; hold_cmd=0;
            do begin
                @(negedge clk);
                rst_n=tick!=0 && !(s==18 && tick%113==0);
                if(!rst_n) begin clear_model(); hold_cmd=0; end
                rsp_ready=s==19 || (draw()%4!=0 && !(s==17 && tick%100<60));
                if(!hold_cmd) begin
                    cmd_valid=queue.size()>0 && (s==19 || draw()%5!=0);
                    if(queue.size()>0) q=queue[0];
                    {cmd_op,cmd_dst,cmd_src,cmd_arg,cmd_data,cmd_mask,cmd_expect}=q;
                    cmd_tag=s==19 ? index[7:0] : (s==17 ? 8'h5a : seed[15:8]);
                    if(!cmd_valid) begin
                        cmd_op=seed[2:0];
                        cmd_data=seed[27:20];
                    end
                end
                #2;
                if(cmd_ready!==(rst_n && (!pending || rsp_ready)) || rsp_valid!==pending)
                    $fatal(1,"handshake case=%0d tick=%0d",s,tick);
                if(pending && {rsp_tag,rsp_status,rsp_data,rsp_depth,rsp_dirty}!=={tag,code,value,d[1:0],dirty})
                    $fatal(1,"response case=%0d tick=%0d tag=%0d",s,tick,tag);
                if(s==19 && rst_n) cycles++;
                hold_cmd=rst_n && cmd_valid && !cmd_ready;
                if(cmd_ready) begin
                    pending=cmd_valid;
                    if(cmd_valid) begin q=queue.pop_front(); execute_command(); index++; end
                end
                tick++;
                if(tick>30000) $fatal;
            end while(queue.size()>0 || pending);
            @(negedge clk);
            cmd_valid=0;
            #2;
            if(rsp_valid || !cmd_ready) $fatal(1,"extra response case=%0d",s);
            passed++;
        end
        $display("PASS %0d",passed);
        $display("PERF_CYCLES %0d",cycles);
        $finish;
    end
endmodule
