// RV32I + Zicsr (M-mode subset) five-stage in-order pipeline.
//
// Stages / pipeline registers:
//   IF  : pc_n is the address requested this cycle, pc_if the address whose
//         instruction is on imem_rdata this cycle
//   IF/ID  (id_*)   ID : decode, register read, immediate
//   ID/EX  (ex_*)   EX : forwarding, ALU, pc+imm adder, branch resolve,
//                        alignment checks
//   EX/MEM (mem_*)  MEM: data bus, CSR file, trap / MRET commit point
//   MEM/WB (wb_*)   WB : retirement observation, register-file write
//
// Original work written for benchmark task T09.

module rv32i_five_stage_cpu (
  input  logic        clk,
  input  logic        rst_n,

  output logic        imem_valid,
  output logic [31:0] imem_addr,
  input  logic [31:0] imem_rdata,

  output logic        dmem_req_valid,
  input  logic        dmem_req_ready,
  output logic        dmem_req_write,
  output logic [31:0] dmem_req_addr,
  output logic [31:0] dmem_req_wdata,
  output logic [3:0]  dmem_req_wstrb,
  input  logic        dmem_rsp_valid,
  output logic        dmem_rsp_ready,
  input  logic [31:0] dmem_rsp_rdata,
  input  logic        dmem_rsp_err,

  output logic        commit_valid,
  output logic [31:0] commit_pc,
  output logic [31:0] commit_insn,
  output logic [4:0]  commit_rd,
  output logic [31:0] commit_wdata,
  output logic [31:0] commit_mem_addr,
  output logic [3:0]  commit_mem_wstrb,
  output logic [31:0] commit_mem_wdata,

  output logic        trap_valid,
  output logic [31:0] trap_pc,
  output logic [31:0] trap_cause,
  output logic [31:0] trap_tval
);

  // ------------------------------------------------------------------
  // Pipeline state
  // ------------------------------------------------------------------
  // IF
  logic [29:0] pc_n;     // address requested this cycle
  logic [29:0] pc_if;    // address whose instruction is on imem_rdata this cycle
  logic        if_valid;
  // IF/ID
  logic        id_valid;
  logic [29:0] id_pc;
  logic [31:0] id_insn;
  logic        id_u1, id_u2;   // predecoded "reads rs1 / rs2"
  logic        id_lu;          // depends on the load-like instruction one ahead
  // ID/EX
  logic        ex_valid;
  logic [29:0] ex_pc;
  logic [31:0] ex_insn;
  logic [31:0] ex_a, ex_b, ex_imm;
  logic [2:0]  ex_a_sel;       // one-hot: register, EX/MEM, MEM/WB
  logic [3:0]  ex_b_sel;       // one-hot: register, EX/MEM, MEM/WB, immediate
  logic [1:0]  ex_s_sel;       // store data: EX/MEM, MEM/WB
  logic [2:0]  ex_op;
  logic        ex_sub, ex_sra, ex_pcrel;
  logic        ex_branch, ex_jal, ex_jalr, ex_load, ex_store;
  logic        ex_csr, ex_csr_wr, ex_mret, ex_exc;
  logic [3:0]  ex_cause;
  logic [4:0]  ex_rd;
  // EX/MEM
  logic        mem_valid;
  logic [29:0] mem_pc;
  logic [31:0] mem_insn;
  logic [31:0] mem_result, mem_wdata;
  logic [3:0]  mem_wstrb;
  logic        mem_req, mem_store, mem_link, mem_csr, mem_csr_wr, mem_mret, mem_exc;
  logic [3:0]  mem_cause;
  logic [4:0]  mem_rd;
  logic        rsp_wait;
  // MEM/WB
  logic        wb_valid, wb_trap, wb_wen, wb_store;
  logic [29:0] wb_pc;
  logic [31:0] wb_insn;
  logic [31:0] wb_result, wb_wdata;
  logic [3:0]  wb_wstrb;
  logic [4:0]  wb_rd;
  logic [3:0]  wb_cause;
  // CSRs
  logic        mie, mpie;
  logic [29:0] mtvec, mepc;
  logic [31:0] mscratch, mcause, mtval;
  // Register file
  logic [31:0] regs [1:31];
  logic [31:1] rf_w;
  logic [31:0] rf_written;

  // Cross-stage control
  logic        stall_mem, loaduse, ex_redirect, mem_redirect;
  logic        d_load, d_csr;
  logic [29:0] ex_target, mem_target;

  // ------------------------------------------------------------------
  // IF: one request per cycle straight from the next-PC register; a stalled
  // fetch re-presents the address of the instruction it is still holding.
  // ------------------------------------------------------------------
  logic        hold_if, redirect;
  assign hold_if    = stall_mem | loaduse;
  assign redirect   = mem_redirect | ex_redirect;
  assign imem_valid = rst_n;
  assign imem_addr  = {hold_if ? pc_if : pc_n, 2'b00};

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      pc_n     <= 30'h2000_0000;   // reset PC 0x8000_0000
      if_valid <= 1'b0;
    end else begin
      if (mem_redirect)     pc_n <= mem_target;
      else if (ex_redirect) pc_n <= ex_target;
      else if (!hold_if)    pc_n <= pc_n + 30'd1;
      if (redirect)         if_valid <= 1'b0;   // request in flight is wrong-path
      else if (!hold_if)    if_valid <= 1'b1;
    end
  end
  always_ff @(posedge clk) begin
    if (!hold_if) pc_if <= pc_n;
  end

  // ------------------------------------------------------------------
  // IF/ID (with a small predecode of the source-register usage)
  // ------------------------------------------------------------------
  logic pd_u1, pd_u2;
  always_comb begin
    case (imem_rdata[6:2])
      5'b01101, 5'b00101, 5'b11011, 5'b00011: pd_u1 = 1'b0;   // LUI AUIPC JAL MISC-MEM
      5'b11100:                               pd_u1 = ~imem_rdata[14];  // CSR immediate forms
      default:                                pd_u1 = 1'b1;
    endcase
    case (imem_rdata[6:2])
      5'b11000, 5'b01000, 5'b01100: pd_u2 = 1'b1;             // BRANCH STORE OP
      default:                      pd_u2 = 1'b0;
    endcase
  end

  // Load-use detection, done while the consumer is still in IF: it compares
  // the arriving instruction with the load / CSR read currently in ID.  Both
  // advance together, so the flag is exact when the producer sits in EX.
  logic lu_next;
  assign lu_next = id_valid & (d_load | d_csr) & (id_insn[11:7] != 5'd0) &
                   ((pd_u1 & (imem_rdata[19:15] == id_insn[11:7])) |
                    (pd_u2 & (imem_rdata[24:20] == id_insn[11:7])));

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      id_valid <= 1'b0;
      id_lu    <= 1'b0;
    end else begin
      if (redirect)      id_valid <= 1'b0;
      else if (!hold_if) id_valid <= if_valid;
      if (!hold_if)        id_lu <= lu_next;
      else if (!stall_mem) id_lu <= 1'b0;      // the bubble has been inserted
    end
  end
  always_ff @(posedge clk) begin
    if (!hold_if) begin
      id_pc   <= pc_if;
      id_insn <= imem_rdata;
      id_u1   <= pd_u1;
      id_u2   <= pd_u2;
    end
  end

  // ------------------------------------------------------------------
  // ID: decode
  // ------------------------------------------------------------------
  logic [6:0]  opc;
  logic [2:0]  f3;
  logic [6:0]  f7;
  logic        d_lui, d_auipc, d_jal, d_jalr, d_branch, d_store;
  logic        d_opimm, d_op, d_fence, d_ecall, d_ebreak, d_mret;
  logic        d_legal, d_illegal;
  logic        csr_known, csr_ro, csr_wr;

  assign opc = id_insn[6:0];
  assign f3  = id_insn[14:12];
  assign f7  = id_insn[31:25];

  always_comb begin
    case (id_insn[31:20])
      12'h300, 12'h305, 12'h340, 12'h341, 12'h342, 12'h343: begin
        csr_known = 1'b1; csr_ro = 1'b0;
      end
      12'h301, 12'hF14: begin
        csr_known = 1'b1; csr_ro = 1'b1;
      end
      default: begin
        csr_known = 1'b0; csr_ro = 1'b0;
      end
    endcase
  end
  assign csr_wr = (f3[1:0] == 2'b01) | (id_insn[19:15] != 5'd0);

  always_comb begin
    d_lui = 1'b0; d_auipc = 1'b0; d_jal = 1'b0; d_jalr = 1'b0; d_branch = 1'b0;
    d_load = 1'b0; d_store = 1'b0; d_opimm = 1'b0; d_op = 1'b0; d_fence = 1'b0;
    d_csr = 1'b0; d_ecall = 1'b0; d_ebreak = 1'b0; d_mret = 1'b0;
    case (opc)
      7'b0110111: d_lui    = 1'b1;
      7'b0010111: d_auipc  = 1'b1;
      7'b1101111: d_jal    = 1'b1;
      7'b1100111: d_jalr   = (f3 == 3'b000);
      7'b1100011: d_branch = (f3[2:1] != 2'b01);
      7'b0000011: d_load   = (f3 == 3'b000) | (f3 == 3'b001) | (f3 == 3'b010) |
                             (f3 == 3'b100) | (f3 == 3'b101);
      7'b0100011: d_store  = (f3 == 3'b000) | (f3 == 3'b001) | (f3 == 3'b010);
      7'b0010011: d_opimm  = (f3 == 3'b001) ? (f7 == 7'b0000000) :
                             (f3 == 3'b101) ? (f7 == 7'b0000000) | (f7 == 7'b0100000) :
                             1'b1;
      7'b0110011: d_op     = (f7 == 7'b0000000) |
                             ((f7 == 7'b0100000) & ((f3 == 3'b000) | (f3 == 3'b101)));
      7'b0001111: d_fence  = (f3 == 3'b000);
      7'b1110011: begin
        if (f3 == 3'b000) begin
          d_ecall  = (id_insn[31:7] == 25'h0000000);
          d_ebreak = (id_insn[31:7] == 25'h0002000);
          d_mret   = (id_insn[31:7] == 25'h0604000);
        end else if (f3 != 3'b100) begin
          d_csr = csr_known & ~(csr_ro & csr_wr);
        end
      end
      default: ;
    endcase
  end
  assign d_legal   = d_lui | d_auipc | d_jal | d_jalr | d_branch | d_load | d_store |
                     d_opimm | d_op | d_fence | d_csr | d_ecall | d_ebreak | d_mret;
  assign d_illegal = ~d_legal;

  logic        d_wr;
  logic [4:0]  ra1, ra2, d_rd;
  assign d_wr = d_lui | d_auipc | d_jal | d_jalr | d_load | d_opimm | d_op | d_csr;
  assign ra1  = id_insn[19:15];
  assign ra2  = id_insn[24:20];
  assign d_rd = d_wr ? id_insn[11:7] : 5'd0;

  // Immediate selected from the opcode alone (legality is handled separately)
  logic [31:0] d_imm;
  always_comb begin
    case (opc[6:2])
      5'b01101, 5'b00101: d_imm = {id_insn[31:12], 12'b0};                        // U
      5'b11011: d_imm = {{12{id_insn[31]}}, id_insn[19:12], id_insn[20],
                         id_insn[30:21], 1'b0};                                   // J
      5'b11000: d_imm = {{20{id_insn[31]}}, id_insn[7], id_insn[30:25],
                         id_insn[11:8], 1'b0};                                    // B
      5'b01000: d_imm = {{20{id_insn[31]}}, id_insn[31:25], id_insn[11:7]};       // S
      5'b11100: d_imm = {27'b0, id_insn[19:15] & {5{f3[2]}}};                     // CSR zimm
      default:  d_imm = {{20{id_insn[31]}}, id_insn[31:20]};                      // I
    endcase
  end

  // Register read with WB write-through; unused rs1 reads as zero
  logic [31:0] rf1, rf2, d_a, d_b;
  logic        ra1_nz, ra2_nz;
  assign ra1_nz = id_u1 & (ra1 != 5'd0);
  assign ra2_nz = id_u2 & (ra2 != 5'd0);
  always_comb begin
    rf1 = 32'b0;
    rf2 = 32'b0;
    for (int i = 1; i < 32; i++) begin
      rf1 = rf1 | (regs[i] & {32{rf_written[i] & (ra1 == 5'(i))}});
      rf2 = rf2 | (regs[i] & {32{rf_written[i] & (ra2 == 5'(i))}});
    end
  end
  assign d_a = ((wb_rd == ra1) ? wb_result : rf1) & {32{ra1_nz}};
  assign d_b = ((wb_rd == ra2) & (ra2 != 5'd0)) ? wb_result : rf2;

  // Forwarding selects, resolved one stage early.  Whenever this instruction
  // moves into EX the older ones move with it, and the whole back end holds
  // together on a data wait, so the selects stay valid for the EX residency.
  logic        m1_ex, m2_ex, m1_mem, m2_mem, d_use_imm;
  assign m1_ex  = ex_valid  & (ex_rd  == ra1) & ra1_nz;
  assign m2_ex  = ex_valid  & (ex_rd  == ra2) & ra2_nz;
  assign m1_mem = mem_valid & (mem_rd == ra1) & ra1_nz;
  assign m2_mem = mem_valid & (mem_rd == ra2) & ra2_nz;
  assign d_use_imm = ~(d_op | d_branch);

  // Load (or CSR read) in EX feeding the instruction in ID: one bubble.
  assign loaduse = id_valid & id_lu;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) ex_valid <= 1'b0;
    else if (mem_redirect) ex_valid <= 1'b0;
    else if (!stall_mem) ex_valid <= id_valid & ~loaduse & ~ex_redirect;
  end
  always_ff @(posedge clk) begin
    if (!stall_mem) begin
      ex_pc      <= id_pc;
      ex_insn    <= id_insn;
      ex_a       <= d_a;
      ex_b       <= d_b;
      ex_imm     <= d_imm;
      ex_a_sel   <= {~m1_ex & m1_mem, m1_ex, ~m1_ex & ~m1_mem};
      ex_b_sel   <= {d_use_imm, ~d_use_imm & ~m2_ex & m2_mem, ~d_use_imm & m2_ex,
                     ~d_use_imm & ~m2_ex & ~m2_mem};
      ex_s_sel   <= {~m2_ex & m2_mem, m2_ex};
      ex_op      <= (d_op | d_opimm) ? f3 : 3'b000;
      ex_sub     <= (d_op & id_insn[30]) | ((d_op | d_opimm) & (f3[2:1] == 2'b01));
      ex_sra     <= id_insn[30];
      ex_pcrel   <= d_branch | d_jal | d_auipc;
      ex_branch  <= d_branch;
      ex_jal     <= d_jal;
      ex_jalr    <= d_jalr;
      ex_load    <= d_load;
      ex_store   <= d_store;
      ex_csr     <= d_csr;
      ex_csr_wr  <= d_csr & csr_wr;
      ex_mret    <= d_mret;
      ex_exc     <= d_illegal | d_ecall | d_ebreak;
      ex_cause   <= d_ecall ? 4'd11 : d_ebreak ? 4'd3 : 4'd2;
      ex_rd      <= d_rd;
    end
  end

  // ------------------------------------------------------------------
  // EX
  // ------------------------------------------------------------------
  logic [31:0] fwd_a, fwd_b, alu_b, alu_bx, alu_sum, alu_out, ex_result, pc_tgt;
  logic        cmp_lt, cmp_eq, alu_cout, alu_lt, alu_ltu;
  logic [31:0] sh_in, sh_res;
  logic [32:0] sh_out;
  logic        sh_left;

  assign fwd_a = ({32{ex_a_sel[0]}} & ex_a) | ({32{ex_a_sel[1]}} & mem_result) |
                 ({32{ex_a_sel[2]}} & wb_result);
  assign alu_b = ({32{ex_b_sel[0]}} & ex_b) | ({32{ex_b_sel[1]}} & mem_result) |
                 ({32{ex_b_sel[2]}} & wb_result) | ({32{ex_b_sel[3]}} & ex_imm);
  assign fwd_b = ex_s_sel[0] ? mem_result : ex_s_sel[1] ? wb_result : ex_b;

  assign alu_bx  = alu_b ^ {32{ex_sub}};
  assign {alu_cout, alu_sum} = {1'b0, fwd_a} + {1'b0, alu_bx} + {32'b0, ex_sub};
  assign alu_ltu = ~alu_cout;
  assign alu_lt  = (fwd_a[31] ^ alu_b[31]) ? fwd_a[31] : alu_sum[31];

  // Dedicated log-depth magnitude comparator for the branches (kept apart
  // from the adder so the redirect decision is not behind the carry chain)
  always_comb begin
    logic [31:0] lt, eq, x, y;
    x  = {fwd_a[31] ^ ~ex_insn[13], fwd_a[30:0]};
    y  = {fwd_b[31] ^ ~ex_insn[13], fwd_b[30:0]};
    lt = ~x & y;
    eq = ~(x ^ y);
    for (int lvl = 0; lvl < 5; lvl++)
      for (int i = 0; i < 32; i++)
        if ((i & ((2 << lvl) - 1)) == 0) begin
          lt[i] = lt[i + (1 << lvl)] | (eq[i + (1 << lvl)] & lt[i]);
          eq[i] = eq[i + (1 << lvl)] & eq[i];
        end
    cmp_lt = lt[0];
    cmp_eq = eq[0];
  end

  assign sh_left = (ex_op == 3'b001);
  always_comb begin
    for (int i = 0; i < 32; i++) sh_in[i] = sh_left ? fwd_a[31 - i] : fwd_a[i];
  end
  assign sh_out = $signed({ex_sra & sh_in[31], sh_in}) >>> alu_b[4:0];
  always_comb begin
    for (int i = 0; i < 32; i++) sh_res[i] = sh_left ? sh_out[31 - i] : sh_out[i];
  end

  always_comb begin
    case (ex_op)
      3'b000: alu_out = alu_sum;
      3'b001: alu_out = sh_res;
      3'b010: alu_out = {31'b0, alu_lt};
      3'b011: alu_out = {31'b0, alu_ltu};
      3'b100: alu_out = fwd_a ^ alu_b;
      3'b101: alu_out = sh_res;
      3'b110: alu_out = fwd_a | alu_b;
      default: alu_out = fwd_a & alu_b;
    endcase
  end

  // Branch / jump resolution.  The redirect is registered into the next-PC
  // register, so a taken control transfer costs three cycles.
  logic        ex_take, ex_tgt_mis, ex_data_mis, ex_exc_o;
  logic [31:0] ex_tgt;
  logic [3:0]  ex_cause_o;
  assign pc_tgt     = {ex_pc, 2'b00} + ex_imm;
  assign ex_take    = ex_jal | ex_jalr |
                      (ex_branch & ((ex_insn[14] ? cmp_lt : cmp_eq) ^ ex_insn[12]));
  assign ex_tgt     = ex_jalr ? {alu_sum[31:1], 1'b0} : pc_tgt;
  assign ex_tgt_mis = ex_take & ex_tgt[1];
  assign ex_target  = ex_tgt[31:2];
  assign ex_redirect = ex_valid & ex_take & ~ex_tgt[1] & ~stall_mem;

  assign ex_data_mis = (ex_load | ex_store) &
                       ((ex_insn[12] & alu_sum[0]) | (ex_insn[13] & (alu_sum[1] | alu_sum[0])));
  assign ex_exc_o   = ex_exc | ex_tgt_mis | ex_data_mis;
  assign ex_cause_o = ex_exc ? ex_cause : ex_tgt_mis ? 4'd0 : ex_load ? 4'd4 : 4'd6;

  // Value carried to MEM: ALU result, data address, CSR source, AUIPC value
  // or the (possibly faulting) control-transfer target.
  assign ex_result = ex_pcrel ? pc_tgt : {alu_out[31:1], alu_out[0] & ~ex_jalr};

  // Store data placed on its byte lanes
  logic [3:0]  ex_wstrb;
  logic [31:0] ex_wdata;
  always_comb begin
    case (ex_insn[13:12])
      2'b00:   ex_wstrb = 4'b0001 << alu_sum[1:0];
      2'b01:   ex_wstrb = alu_sum[1] ? 4'b1100 : 4'b0011;
      default: ex_wstrb = 4'b1111;
    endcase
    if (!ex_store | ex_data_mis) ex_wstrb = 4'b0000;
    case (ex_insn[13:12])
      2'b00:   ex_wdata = {4{fwd_b[7:0]}};
      2'b01:   ex_wdata = {2{fwd_b[15:0]}};
      default: ex_wdata = fwd_b;
    endcase
    for (int i = 0; i < 4; i++)
      if (!ex_wstrb[i]) ex_wdata[8*i +: 8] = 8'h00;
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) mem_valid <= 1'b0;
    else if (mem_redirect) mem_valid <= 1'b0;
    else if (!stall_mem) mem_valid <= ex_valid;
  end
  always_ff @(posedge clk) begin
    if (!stall_mem) begin
      mem_pc     <= ex_pc;
      mem_insn   <= ex_insn;
      mem_result <= ex_result;
      mem_wdata  <= ex_wdata;
      mem_wstrb  <= ex_wstrb;
      mem_req    <= (ex_load | ex_store) & ~ex_data_mis;
      mem_store  <= ex_store;
      mem_link   <= (ex_jal | ex_jalr) & ~ex_tgt_mis;
      mem_csr    <= ex_csr;
      mem_csr_wr <= ex_csr_wr;
      mem_mret   <= ex_mret;
      mem_exc    <= ex_exc_o;
      mem_cause  <= ex_cause_o;
      mem_rd     <= ex_rd;
    end
  end

  // ------------------------------------------------------------------
  // MEM: data bus, CSRs, trap / MRET
  // ------------------------------------------------------------------
  logic        rsp_fire, bus_err, trap, mret_go;
  logic [3:0]  cause;
  logic [31:0] tval;

  assign dmem_req_valid = mem_valid & mem_req & ~rsp_wait;
  assign dmem_req_write = mem_store;
  assign dmem_req_addr  = {mem_result[31:2], 2'b00};
  assign dmem_req_wdata = mem_wdata;
  assign dmem_req_wstrb = mem_wstrb;
  assign dmem_rsp_ready = rsp_wait;

  assign rsp_fire  = rsp_wait & dmem_rsp_valid;
  assign stall_mem = mem_valid & mem_req & ~rsp_fire;
  assign bus_err   = mem_valid & mem_req & rsp_fire & dmem_rsp_err;
  assign trap      = (mem_valid & mem_exc) | bus_err;
  assign cause     = mem_exc ? mem_cause : {2'b01, mem_store, 1'b1};
  // mtval: instruction word for illegal instructions, zero for ECALL/EBREAK,
  // otherwise the faulting data address or control-transfer target.
  assign tval      = !mem_exc ? mem_result :
                     (mem_cause == 4'd2) ? mem_insn :
                     (mem_cause[1:0] == 2'b11) ? 32'b0 : mem_result;
  assign mret_go   = mem_valid & mem_mret;
  assign mem_redirect = trap | mret_go;
  assign mem_target   = trap ? mtvec : mepc;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) rsp_wait <= 1'b0;
    else if (dmem_req_valid & dmem_req_ready) rsp_wait <= 1'b1;
    else if (rsp_fire) rsp_wait <= 1'b0;
  end

  // Load data extraction
  logic [31:0] ld_sh, ld_data;
  assign ld_sh = dmem_rsp_rdata >> {mem_result[1:0], 3'b000};
  always_comb begin
    case (mem_insn[13:12])
      2'b00:   ld_data = {{24{~mem_insn[14] & ld_sh[7]}}, ld_sh[7:0]};
      2'b01:   ld_data = {{16{~mem_insn[14] & ld_sh[15]}}, ld_sh[15:0]};
      default: ld_data = ld_sh;
    endcase
  end

  // CSR read / modify
  logic [31:0] csr_rdata, csr_wdata;
  logic        csr_we;
  always_comb begin
    case (mem_insn[31:20])
      12'h300: csr_rdata = {19'b0, 2'b11, 3'b0, mpie, 3'b0, mie, 3'b0};
      12'h301: csr_rdata = 32'h4000_0100;
      12'h305: csr_rdata = {mtvec, 2'b00};
      12'h340: csr_rdata = mscratch;
      12'h341: csr_rdata = {mepc, 2'b00};
      12'h342: csr_rdata = mcause;
      12'h343: csr_rdata = mtval;
      default: csr_rdata = 32'b0;
    endcase
  end
  assign csr_wdata = mem_insn[13] ? (mem_insn[12] ? (csr_rdata & ~mem_result)
                                                  : (csr_rdata | mem_result))
                                  : mem_result;
  assign csr_we    = mem_valid & mem_csr_wr;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      mie      <= 1'b0;
      mpie     <= 1'b0;
      mtvec    <= 30'h2000_0000;
      mepc     <= 30'b0;
      mscratch <= 32'b0;
      mcause   <= 32'b0;
      mtval    <= 32'b0;
    end else if (trap) begin
      mepc   <= mem_pc;
      mcause <= {28'b0, cause};
      mtval  <= tval;
      mpie   <= mie;
      mie    <= 1'b0;
    end else if (mret_go) begin
      mie    <= mpie;
      mpie   <= 1'b1;
    end else if (csr_we) begin
      case (mem_insn[31:20])
        12'h300: begin mie <= csr_wdata[3]; mpie <= csr_wdata[7]; end
        12'h305: mtvec    <= csr_wdata[31:2];
        12'h340: mscratch <= csr_wdata;
        12'h341: mepc     <= csr_wdata[31:2];
        12'h342: mcause   <= csr_wdata;
        12'h343: mtval    <= csr_wdata;
        default: ;
      endcase
    end
  end

  // ------------------------------------------------------------------
  // MEM/WB.  The payload holds while MEM waits on the bus so that the
  // retired value stays available to the forwarding network.
  // ------------------------------------------------------------------
  logic        mem_load_ok;
  logic [31:0] mem_out;
  logic [29:0] mem_pc_inc;
  assign mem_load_ok = mem_req & ~mem_store;
  assign mem_pc_inc  = mem_pc + 30'd1;
  assign mem_out     = trap        ? tval :
                       mem_load_ok ? ld_data :
                       mem_csr     ? csr_rdata :
                       mem_link    ? {mem_pc_inc, 2'b00} : mem_result;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wb_valid <= 1'b0;
      wb_trap  <= 1'b0;
      wb_rd    <= 5'd0;
      wb_wstrb <= 4'd0;
      wb_wen   <= 1'b0;
      wb_store <= 1'b0;
    end else begin
      wb_valid <= mem_valid & ~stall_mem & ~trap;
      wb_trap  <= trap;
      if (!stall_mem) begin
        wb_rd    <= (mem_valid & ~trap) ? mem_rd    : 5'd0;
        wb_wstrb <= (mem_valid & ~trap) ? mem_wstrb : 4'd0;
        wb_wen   <= mem_valid & ~trap & (mem_rd != 5'd0);
        wb_store <= mem_valid & ~trap & (mem_wstrb != 4'd0);
      end
    end
  end
  always_ff @(posedge clk) begin
    if (!stall_mem) begin
      wb_pc     <= mem_pc;
      wb_insn   <= mem_insn;
      wb_result <= mem_out;
      wb_wdata  <= mem_wdata;
      wb_cause  <= cause;
    end
  end

  // ------------------------------------------------------------------
  // WB: register file (x0 and never-written registers read as zero)
  // ------------------------------------------------------------------
  assign rf_written = {rf_w, 1'b0};
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) rf_w <= 31'b0;
    else if (wb_wen) rf_w[wb_rd] <= 1'b1;
  end
  always_ff @(posedge clk) begin
    if (wb_wen) regs[wb_rd] <= wb_result;
  end

  // Retirement / trap observation (outputs only)
  assign commit_valid     = wb_valid;
  assign commit_pc        = {wb_pc, 2'b00};
  assign commit_insn      = wb_insn;
  assign commit_rd        = wb_rd;
  assign commit_wdata     = wb_wen ? wb_result : 32'b0;
  assign commit_mem_addr  = wb_store ? {wb_result[31:2], 2'b00} : 32'b0;
  assign commit_mem_wstrb = wb_wstrb;
  assign commit_mem_wdata = wb_store ? wb_wdata : 32'b0;
  assign trap_valid       = wb_trap;
  assign trap_pc          = {wb_pc, 2'b00};
  assign trap_cause       = {28'b0, wb_cause};
  assign trap_tval        = wb_result;

endmodule
