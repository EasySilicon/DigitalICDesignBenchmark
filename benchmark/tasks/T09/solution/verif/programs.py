"""Directed, cycle-check and random program generators for the T09 self-checks.

Every generator returns an `Asm` whose image is executed both by the RTL
(through verif/tb_cpu.sv) and by the reference model (verif/rvmodel.py).
"""

import random

from rvasm import Asm, BASE, TOHOST, _b

DATA = 0x8002_0000          # scratch data region used by the tests
TOP_WORD = 0x8003_FFFC      # highest word of the 256 KiB image
BAD_HI = 0x8004_0000        # first address above the image (bus error)
BAD_LO = 0x7FFF_FFF0        # below the image (bus error)
EDGE = [0, 1, 2, 0xFFFF_FFFF, 0x8000_0000, 0x7FFF_FFFF, 0x8000_0001, 0xFFFF_FFFE,
        0x5555_5555, 0xAAAA_AAAA, 0x0000_FFFF, 0xFFFF_0000, 31, 32, 0x800, 0x7FF]


def prologue(a, handler=True):
    """Install a skip-the-faulting-instruction trap handler and set x28=DATA."""
    if handler:
        a.la(31, "handler")
        a.csrrw(0, "mtvec", 31)
    a.li(28, DATA)
    a.jal(0, "main")
    if handler:
        a.label("handler")
        a.csrrs(29, "mcause", 0)
        a.csrrs(30, "mtval", 0)
        a.csrrs(30, "mepc", 0)
        a.addi(30, 30, 4)
        a.csrrw(0, "mepc", 30)
        a.mret()
    a.label("main")
    return a


def new(handler=True):
    return prologue(Asm(), handler)


# ----------------------------------------------------------------------
# CPU-DIR-INT
# ----------------------------------------------------------------------
def int_alu_rr(rng):
    a = new()
    vals = EDGE + [rng.getrandbits(32) for _ in range(6)]
    for _ in range(14):
        a.li(1, rng.choice(vals)); a.li(2, rng.choice(vals))
        for f3, f7 in [(0, 0), (0, 0x20), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (5, 0x20),
                       (6, 0), (7, 0)]:
            a.op(f3, f7, 3 + f3, 1, 2)
        a.op(0, 0x20, 12, 2, 1)
    return a.finish()


def int_alu_imm(rng):
    a = new()
    imms = [0, 1, -1, 2047, -2048, 0x555, -0x556, 31, 16]
    for _ in range(10):
        a.li(1, rng.choice(EDGE + [rng.getrandbits(32)]))
        for f3 in (0, 2, 3, 4, 6, 7):
            a.opi(f3, 3 + f3, 1, rng.choice(imms))
            a.opi(f3, 11, 1, rng.randint(-2048, 2047))
    return a.finish()


def int_shifts(rng):
    a = new()
    for value in (0x8000_0001, 0x7FFF_FFFF, rng.getrandbits(32), 0xFFFF_FFFF, 1):
        a.li(1, value)
        for sh in (0, 1, 2, 7, 8, 15, 16, 30, 31, rng.randrange(32)):
            a.slli(3, 1, sh); a.srli(4, 1, sh); a.srai(5, 1, sh)
            a.li(2, sh + 32 * rng.randrange(4))     # only the low five bits count
            a.sll(6, 1, 2); a.srl(7, 1, 2); a.sra(8, 1, 2)
    return a.finish()


def int_compare(rng):
    a = new()
    pairs = [(0, 0), (1, 0), (0, 1), (0xFFFF_FFFF, 0), (0, 0xFFFF_FFFF),
             (0x8000_0000, 0x7FFF_FFFF), (0x7FFF_FFFF, 0x8000_0000),
             (0x8000_0000, 0x8000_0000), (0xFFFF_FFFF, 0xFFFF_FFFE)]
    pairs += [(rng.getrandbits(32), rng.getrandbits(32)) for _ in range(6)]
    for x, y in pairs:
        a.li(1, x); a.li(2, y)
        a.slt(3, 1, 2); a.sltu(4, 1, 2); a.slt(5, 2, 1); a.sltu(6, 2, 1)
        a.slti(7, 1, rng.choice([0, -1, 1, 2047, -2048]))
        a.sltiu(8, 1, rng.choice([0, -1, 1, 2047, -2048]))
    return a.finish()


def int_lui_auipc(rng):
    a = new()
    for imm in (0, 1, 0xFFFFF, 0x80000, 0x7FFFF, rng.getrandbits(20), rng.getrandbits(20)):
        a.lui(1, imm); a.auipc(2, imm); a.lui(0, imm); a.auipc(0, imm)
        a.add(3, 1, 2)
    return a.finish()


def int_branches(rng):
    """All six branches, taken and not taken, forwards."""
    a = new()
    pairs = [(0, 0), (1, 2), (2, 1), (0xFFFF_FFFF, 1), (1, 0xFFFF_FFFF),
             (0x8000_0000, 0x7FFF_FFFF), (rng.getrandbits(32), rng.getrandbits(32))]
    n = 0
    a.li(10, 0)
    for x, y in pairs:
        a.li(1, x); a.li(2, y)
        for f3 in (0, 1, 4, 5, 6, 7):
            a.branch(f3, 1, 2, f"t{n}")
            a.addi(10, 10, 1)          # executed only when not taken
            a.addi(11, 10, 3)
            a.label(f"t{n}")
            a.addi(12, 10, 5)
            n += 1
    return a.finish()


def int_backward_loop(rng):
    a = new()
    count = rng.randint(3, 9)
    a.li(1, count); a.li(2, 0); a.li(3, 0)
    a.label("loop")
    a.add(2, 2, 1)
    a.addi(3, 3, 3)
    a.addi(1, 1, -1)
    a.bne(1, 0, "loop")
    a.li(4, -count)
    a.label("loop2")
    a.addi(4, 4, 1)
    a.sub(2, 2, 4)
    a.blt(4, 0, "loop2")
    a.li(5, count)
    a.label("loop3")
    a.addi(5, 5, -1)
    a.bgeu(5, 3, "out")              # not taken: 5 < 3*count
    a.bltu(0, 5, "loop3")
    a.label("out")
    return a.finish()


def int_jal(rng):
    a = new()
    a.li(5, 0)
    a.jal(1, "f1")
    a.addi(5, 5, 100)                # wrong path
    a.addi(5, 5, 200)                # wrong path
    a.label("back")
    a.addi(5, 5, 7)
    a.jal(0, "end")
    a.addi(5, 5, 300)
    a.label("f1")
    a.addi(5, 5, 1)
    a.jal(2, "back")                 # backwards jal with link
    a.addi(5, 5, 400)
    a.label("end")
    a.add(6, 1, 2)
    a.jal(6, "end2")                 # link then immediately used
    a.label("end2")
    a.addi(7, 6, 0)
    return a.finish()


def int_jalr(rng):
    a = new()
    odd = rng.choice([0, 1])
    a.li(5, 0)
    a.la(1, "tgt")
    a.addi(1, 1, 1)                  # bit 0 set: must be cleared by JALR
    a.jalr(2, 1, 0)
    a.addi(5, 5, 100)                # wrong path
    a.addi(5, 5, 200)
    a.label("tgt")
    a.addi(5, 5, 1)
    a.la(3, "tgt2")
    a.addi(3, 3, -16 + odd)
    a.jalr(3, 3, 16)                 # rd == rs1, positive offset
    a.addi(5, 5, 300)
    a.label("tgt2")
    a.addi(6, 3, 0)                  # link value of the previous jalr
    a.la(4, "tgt3")
    a.addi(4, 4, 2047)
    a.jalr(0, 4, -2047)              # negative offset, no link
    a.addi(5, 5, 500)
    a.label("tgt3")
    a.la(7, "tgt4")
    a.jalr(8, 7, 1)                  # odd immediate: bit 0 cleared after the add
    a.addi(5, 5, 600)
    a.label("tgt4")
    a.add(9, 8, 2)
    return a.finish()


def int_x0(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    a.addi(0, 1, 5); a.add(2, 0, 0)
    a.lui(0, 0xABCDE); a.add(3, 0, 1)
    a.add(0, 1, 1); a.sub(4, 0, 1)
    a.sw(1, 28, 0); a.lw(0, 28, 0); a.add(5, 0, 0)
    a.csrrw(0, "mscratch", 1); a.csrrs(0, "mscratch", 0); a.or_(6, 0, 0)
    a.jal(0, "n1"); a.label("n1"); a.addi(7, 0, 9)
    a.la(8, "n2"); a.jalr(0, 8, 0); a.label("n2"); a.xor(9, 0, 0)
    a.slti(0, 1, 5); a.sltiu(10, 0, 1)
    return a.finish()


def int_wrap(rng):
    a = new()
    a.li(1, 0x7FFF_FFFF); a.addi(2, 1, 1); a.addi(3, 2, -1); a.add(4, 1, 1)
    a.li(5, 0x8000_0000); a.sub(6, 5, 1); a.sub(7, 0, 5); a.add(8, 5, 5)
    for _ in range(12):
        a.li(9, rng.getrandbits(32)); a.add(10, 10, 9); a.sub(11, 11, 10); a.xor(12, 11, 10)
    return a.finish()


def int_fib(rng):
    a = new()
    n = rng.randint(8, 20)
    a.li(1, 0); a.li(2, 1); a.li(3, n)
    a.label("loop")
    a.add(4, 1, 2); a.addi(1, 2, 0); a.addi(2, 4, 0)
    a.addi(3, 3, -1)
    a.bne(3, 0, "loop")
    a.slli(5, 4, 3); a.srai(6, 5, 2); a.and_(7, 6, 4); a.or_(8, 7, 1); a.andi(9, 8, 0x7F)
    return a.finish()


# ----------------------------------------------------------------------
# CPU-DIR-MEM
# ----------------------------------------------------------------------
def mem_word(rng):
    a = new()
    for off in (0, 4, 8, 2044, -4, -2048, rng.randrange(-512, 511) * 4):
        a.li(1, rng.getrandbits(32))
        a.sw(1, 28, off); a.lw(2, 28, off); a.add(3, 2, 1)
    return a.finish()


def mem_byte_lanes(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.sw(1, 28, 0)
    for lane in range(4):
        a.li(2, rng.choice([0x80, 0x7F, 0xFF, rng.getrandbits(32)]))
        a.sb(2, 28, lane)
        a.lw(3, 28, 0); a.lb(4, 28, lane); a.lbu(5, 28, lane)
    for lane in range(4):
        a.lb(6, 28, lane); a.lbu(7, 28, lane)
    return a.finish()


def mem_half_lanes(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.sw(1, 28, 16)
    for lane in (0, 2):
        a.li(2, rng.choice([0x8000, 0x7FFF, 0xFFFF, rng.getrandbits(32)]))
        a.sh(2, 28, 16 + lane)
        a.lw(3, 28, 16); a.lh(4, 28, 16 + lane); a.lhu(5, 28, 16 + lane)
    for lane in (0, 2):
        a.lh(6, 28, 16 + lane); a.lhu(7, 28, 16 + lane)
    return a.finish()


def mem_sign_ext(rng):
    a = new()
    a.put_word(DATA + 32, 0x807F_FF00)
    a.put_word(DATA + 36, 0x7FFF_8000)
    a.put_word(DATA + 40, rng.getrandbits(32))
    for off in (32, 36, 40):
        for lane in range(4):
            a.lb(1, 28, off + lane); a.lbu(2, 28, off + lane); a.sub(3, 1, 2)
        for lane in (0, 2):
            a.lh(4, 28, off + lane); a.lhu(5, 28, off + lane); a.sub(6, 4, 5)
        a.lw(7, 28, off)
    return a.finish()


def mem_same_addr(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.li(2, rng.getrandbits(32))
    a.sw(1, 28, 64); a.lw(3, 28, 64)            # store then load, adjacent
    a.sw(2, 28, 64); a.sw(1, 28, 64); a.lw(4, 28, 64)
    a.sb(2, 28, 65); a.lw(5, 28, 64); a.sh(2, 28, 66); a.lw(6, 28, 64)
    a.lw(7, 28, 64); a.sw(7, 28, 68); a.lw(8, 28, 68)   # load -> store data -> load
    a.addi(9, 28, 64); a.sw(9, 9, 0); a.lw(10, 9, 0); a.lw(11, 10, 0)
    return a.finish()


def mem_boundary(rng):
    a = new()
    a.li(20, TOP_WORD)
    a.li(1, rng.getrandbits(32))
    a.sw(1, 20, 0); a.lw(2, 20, 0)
    a.sb(1, 20, 3); a.lbu(3, 20, 3); a.lb(4, 20, 3)
    a.sh(1, 20, 2); a.lhu(5, 20, 2); a.lh(6, 20, 2)
    a.addi(21, 20, 4)
    a.lw(7, 21, -4); a.lbu(8, 21, -1)           # negative offsets from above the image
    a.li(22, BASE)
    a.lw(9, 22, 0); a.lbu(10, 22, 1)            # lowest word (code)
    a.li(23, TOHOST)
    a.lw(11, 23, 0)                             # tohost reads back zero
    a.sw(0, 23, 0)                              # writing zero is not a result
    a.lw(12, 23, -4); a.lw(13, 23, 4)
    return a.finish()


def mem_fence(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.li(2, rng.getrandbits(32))
    a.sw(1, 28, 96); a.fence(); a.lw(3, 28, 96)
    a.fence(0, 0); a.sw(2, 28, 96); a.fence(3, 5); a.fence(); a.lw(4, 28, 96)
    a.word(0x0FF0_000F | (5 << 7) | (6 << 15))  # rd/rs1 fields set: still a no-op
    a.add(5, 3, 4)
    return a.finish()


def mem_copy_loop(rng):
    a = new()
    n = rng.randint(4, 9)
    for i in range(n):
        a.put_word(DATA + 128 + 4 * i, rng.getrandbits(32))
    a.addi(1, 28, 128); a.addi(2, 28, 512); a.li(3, n); a.li(6, 0)
    a.label("loop")
    a.lw(4, 1, 0); a.sw(4, 2, 0)
    a.lbu(5, 1, 1); a.add(6, 6, 5); a.sb(6, 2, 2)
    a.addi(1, 1, 4); a.addi(2, 2, 4); a.addi(3, 3, -1)
    a.bne(3, 0, "loop")
    a.lw(7, 28, 512)
    return a.finish()


def mem_x0(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    a.sw(1, 28, 200); a.lw(0, 28, 200); a.lb(0, 28, 201); a.add(2, 0, 0)
    a.sw(0, 28, 200); a.lw(3, 28, 200); a.sb(0, 28, 205); a.sh(0, 28, 206)
    a.lw(4, 28, 204)
    return a.finish()


def mem_mixed_sizes(rng):
    a = new()
    for i in range(10):
        a.li(1, rng.getrandbits(32))
        off = 256 + 4 * rng.randrange(8)
        kind = rng.randrange(3)
        if kind == 0:
            a.sb(1, 28, off + rng.randrange(4))
        elif kind == 1:
            a.sh(1, 28, off + 2 * rng.randrange(2))
        else:
            a.sw(1, 28, off)
        a.load(rng.choice([0, 4]), 2, 28, 256 + rng.randrange(32))
        a.load(rng.choice([1, 5]), 3, 28, 256 + 2 * rng.randrange(16))
        a.lw(4, 28, 256 + 4 * rng.randrange(8))
    return a.finish()


# ----------------------------------------------------------------------
# CPU-DIR-HAZ
# ----------------------------------------------------------------------
def haz_ex_ex(rng):
    a = new()
    a.li(1, rng.getrandbits(12))
    for _ in range(8):
        a.addi(2, 1, rng.randint(-50, 50)); a.add(3, 2, 1); a.sub(4, 3, 2)
        a.xor(5, 4, 3); a.slli(6, 5, 1); a.or_(1, 6, 5)
    return a.finish()


def haz_mem_wb(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.li(2, rng.getrandbits(32))
    for _ in range(6):
        a.add(3, 1, 2); a.nop(); a.add(4, 3, 1)              # one gap
        a.sub(5, 4, 2); a.nop(); a.nop(); a.xor(6, 5, 4)     # two gaps (write-through)
        a.add(7, 6, 5); a.nop(); a.nop(); a.nop(); a.add(1, 7, 6)
        a.add(8, 1, 7); a.add(9, 1, 8); a.add(2, 8, 9)       # both EX/MEM and MEM/WB
    return a.finish()


def haz_dual_source(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    for _ in range(6):
        a.addi(2, 1, rng.randint(1, 99)); a.add(3, 2, 2); a.sub(4, 3, 3)
        a.addi(5, 3, 1); a.nop(); a.xor(6, 5, 5); a.sltu(7, 5, 5); a.add(1, 3, 5)
    return a.finish()


def haz_load_use(rng):
    a = new()
    for i in range(6):
        a.put_word(DATA + 4 * i, rng.getrandbits(32))
    a.li(9, 0)
    for i in range(6):
        a.lw(1, 28, 4 * i); a.add(2, 1, 9)                  # load-use on rs1
        a.lw(3, 28, 4 * i); a.sub(4, 2, 3)                  # load-use on rs2
        a.lbu(5, 28, 4 * i + 1); a.add(6, 5, 5)             # both sources
        a.lh(7, 28, 4 * i + 2); a.nop(); a.add(9, 7, 6)     # one gap
    return a.finish()


def haz_load_branch(rng):
    a = new()
    a.put_word(DATA, 5); a.put_word(DATA + 4, 5); a.put_word(DATA + 8, rng.randrange(1, 9))
    a.li(10, 0)
    a.lw(1, 28, 0); a.lw(2, 28, 4)
    a.beq(1, 2, "l1"); a.addi(10, 10, 1); a.label("l1")     # load -> branch (rs2 adjacent)
    a.lw(3, 28, 8)
    a.bne(3, 1, "l2"); a.addi(10, 10, 2); a.label("l2")     # load -> branch (rs1 adjacent)
    a.lw(4, 28, 8)
    a.blt(4, 0, "l3"); a.addi(10, 10, 4); a.label("l3")     # not taken
    a.lw(5, 28, 0); a.nop()
    a.bgeu(5, 2, "l4"); a.addi(10, 10, 8); a.label("l4")
    return a.finish()


def haz_load_store(rng):
    a = new()
    a.put_word(DATA, rng.getrandbits(32)); a.put_word(DATA + 4, DATA + 64)
    a.lw(1, 28, 0); a.sw(1, 28, 32)             # load -> store data
    a.lw(2, 28, 4); a.sw(1, 2, 0)               # load -> store address
    a.lw(3, 28, 4); a.lw(4, 3, 0)               # load -> load address
    a.lw(5, 28, 4); a.sw(5, 5, 4)               # load -> store address and data
    a.lw(6, 28, 32); a.lw(7, 28, 68)
    a.lb(8, 28, 1); a.sb(8, 28, 41); a.lw(9, 28, 40)
    return a.finish()


def haz_repeated_rd(rng):
    a = new()
    a.li(1, 3)
    for _ in range(5):
        a.addi(2, 1, 1); a.addi(2, 2, 1); a.addi(2, 2, 1); a.add(3, 2, 2)
        a.addi(4, 0, 11); a.addi(4, 0, 22); a.addi(4, 0, 33); a.add(5, 4, 1)
        a.addi(6, 0, 1); a.addi(6, 0, 2); a.nop(); a.add(7, 6, 6)
        a.lw(8, 28, 0); a.addi(8, 0, 77); a.add(1, 8, 2)     # ALU overrides a load
    return a.finish()


def haz_x0(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    a.addi(0, 1, 123); a.add(2, 0, 0); a.addi(3, 0, 1)
    a.add(0, 1, 1); a.nop(); a.sub(4, 1, 0)
    a.sw(1, 28, 0); a.lw(0, 28, 0); a.add(5, 0, 1)          # load to x0: no stall needed
    a.lw(0, 28, 0); a.sw(0, 28, 4); a.lw(6, 28, 4)
    a.csrrw(0, "mscratch", 1); a.csrrs(0, "mscratch", 0); a.add(7, 0, 0)
    return a.finish()


def haz_jalr_fwd(rng):
    a = new()
    a.la(1, "t1"); a.jalr(2, 1, 0)                          # EX->EX into jalr
    a.addi(9, 0, 1)
    a.label("t1")
    a.la(3, "t2"); a.sw(3, 28, 0); a.lw(4, 28, 0); a.jalr(5, 4, 0)   # load -> jalr
    a.addi(9, 0, 2)
    a.label("t2")
    a.jal(6, "t3"); a.label("t3"); a.addi(7, 6, 0); a.add(8, 6, 7)   # link forwarding
    return a.finish()


def haz_branch_fwd(rng):
    a = new()
    a.li(10, 0)
    for i in range(6):
        v = rng.randint(-5, 5)
        a.addi(1, 0, v); a.addi(2, 0, rng.randint(-5, 5))
        a.branch(rng.choice([0, 1, 4, 5, 6, 7]), 1, 2, f"b{i}")
        a.addi(10, 10, 1)
        a.label(f"b{i}")
        a.addi(3, 10, 1); a.nop()
        a.branch(rng.choice([0, 1, 4, 5, 6, 7]), 3, 1, f"c{i}")
        a.addi(10, 10, 16)
        a.label(f"c{i}")
    return a.finish()


def haz_csr_use(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    a.csrrw(2, "mscratch", 1); a.add(3, 2, 1)               # CSR read used at once
    a.csrrs(4, "mscratch", 0); a.sw(4, 28, 0)
    a.addi(5, 0, 0x55); a.csrrw(6, "mscratch", 5)           # EX->EX into CSR source
    a.csrrs(7, "mscratch", 0); a.csrrw(0, "mscratch", 7); a.csrrs(8, "mscratch", 7)
    a.lw(9, 28, 0); a.csrrw(10, "mscratch", 9); a.csrrs(11, "mscratch", 0)
    return a.finish()


def haz_store_fwd(rng):
    a = new()
    for i in range(6):
        a.addi(1, 0, rng.randint(-99, 99)); a.sw(1, 28, 4 * i)   # EX->EX into store data
        a.addi(2, 28, 4 * i); a.sb(1, 2, 1)                      # into store address
        a.addi(3, 0, i); a.nop(); a.sh(3, 28, 4 * i + 2)
        a.lw(4, 28, 4 * i)
    return a.finish()


# ----------------------------------------------------------------------
# CPU-DIR-TRAP
# ----------------------------------------------------------------------
def trap_wrong_path_branch(rng):
    a = new()
    a.li(1, 0x111); a.li(2, 0x222); a.li(3, 1)
    a.beq(3, 3, "ok1")
    a.sw(2, 28, 0)                     # wrong path stores must never reach the bus
    a.sw(2, 28, 4)
    a.sw(2, 28, 8)
    a.label("ok1")
    a.sw(1, 28, 12)
    a.bne(3, 0, "ok2")
    a.lw(4, 28, 0)                     # wrong path load
    a.sw(2, 28, 16)
    a.label("ok2")
    a.sw(1, 28, 20)
    a.beq(3, 0, "bad")                 # not taken: following stores are correct path
    a.sw(1, 28, 24)
    a.label("bad")
    a.lw(5, 28, 0); a.lw(6, 28, 24)
    return a.finish()


def trap_wrong_path_jal(rng):
    a = new()
    a.li(1, 0x333); a.li(2, 0x444)
    a.jal(5, "j1")
    a.sw(2, 28, 0); a.sw(2, 28, 4); a.ecall()
    a.label("j1")
    a.sw(1, 28, 8)
    a.jal(0, "j2")
    a.word(0)                           # illegal on the wrong path: no trap
    a.sw(2, 28, 12)
    a.label("j2")
    a.sw(1, 28, 16)
    return a.finish()


def trap_wrong_path_jalr(rng):
    a = new()
    a.li(1, 0x555); a.li(2, 0x666)
    a.la(3, "r1"); a.jalr(4, 3, 0)
    a.sw(2, 28, 0); a.sw(2, 28, 4); a.ebreak()
    a.label("r1")
    a.sw(1, 28, 8)
    a.la(3, "r2"); a.sw(3, 28, 32); a.lw(6, 28, 32); a.jalr(0, 6, 0)
    a.sw(2, 28, 12); a.lw(7, 28, 99)
    a.label("r2")
    a.sw(1, 28, 16)
    return a.finish()


def trap_branch_load_use(rng):
    a = new()
    a.put_word(DATA, 7); a.put_word(DATA + 4, 7)
    a.li(10, 0)
    a.lw(1, 28, 0)
    a.beq(1, 0, "x1")                  # load-use then not taken
    a.lw(2, 28, 4)
    a.beq(1, 2, "x2")                  # load-use, taken, load right behind it
    a.lw(3, 28, 8)                     # wrong path load: no bus request
    a.sw(1, 28, 12)
    a.label("x1")
    a.addi(10, 10, 1)
    a.label("x2")
    a.lw(4, 28, 0)
    a.bne(4, 2, "x3")                  # not taken
    a.lw(5, 28, 4)
    a.add(6, 5, 4)
    a.label("x3")
    return a.finish()


def trap_illegal(rng):
    a = new()
    words = [0x0000_0000, 0xFFFF_FFFF, 0x0000_100F,           # zero, ones, FENCE.I
             0x0200_0033,                                     # MUL (M extension)
             0x4000_1033, 0x4000_2033, 0x2000_0033,           # bad funct7 on OP
             0x4000_1013, 0x0200_5013, 0x8000_5013,           # bad shift immediates
             0x0000_3003, 0x0000_6003, 0x0000_7003,           # LD/LWU/bad load widths
             0x0000_3023, 0x0000_4023,                        # bad store widths
             0x0000_2063, 0x0000_3063,                        # bad branch funct3
             0x0000_1067, 0x0000_2067,                        # JALR funct3 != 0
             0x1050_0073, 0x1020_0073, 0x0020_0073,           # WFI, SRET, URET
             0x0000_4073, 0x3020_00F3, 0x0000_0173,           # SYSTEM f3=4, mret/ecall with fields
             0x0000_0057, 0x0000_007F, 0x0000_0012, 0x0000_0001,
             0x0000_202F, 0x0000_0053, 0x0000_101B]
    rng.shuffle(words)
    a.li(1, 0x777)
    for w in words[:rng.randint(14, len(words))]:
        a.word(w)
        a.sw(1, 28, 0)                 # younger store executes only after the handler
        a.addi(1, 1, 1)
    return a.finish()


def trap_ecall_ebreak(rng):
    a = new()
    a.li(1, 1)
    for _ in range(4):
        a.ecall(); a.addi(1, 1, 1); a.add(2, 29, 30)
        a.ebreak(); a.addi(1, 1, 2); a.add(3, 29, 30)
        a.csrrs(4, "mstatus", 0); a.csrrs(5, "mcause", 0); a.csrrs(6, "mepc", 0)
        a.csrrs(7, "mtval", 0)
    return a.finish()


def trap_misaligned_data(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.sw(1, 28, 0); a.sw(1, 28, 4)
    for off in (1, 2, 3):
        a.lw(2, 28, off); a.sw(1, 28, off)
    for off in (1, 3):
        a.lh(3, 28, off); a.lhu(4, 28, off); a.sh(1, 28, off)
    a.li(20, BAD_HI)
    a.lw(5, 20, 1); a.sh(1, 20, 3); a.lh(5, 20, 1)   # misaligned beats access fault
    a.lw(6, 28, 0); a.lw(7, 28, 4)
    a.addi(8, 0, 5); a.lw(8, 28, 2); a.add(9, 8, 8)  # faulting load keeps old rd
    return a.finish()


def trap_access_fault(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.li(20, BAD_HI); a.li(21, BAD_LO); a.li(22, TOP_WORD)
    a.addi(2, 0, 9)
    a.lw(2, 20, 0); a.add(3, 2, 2)                   # rd unchanged
    a.sw(1, 20, 0); a.sw(1, 28, 0)                   # younger store after return
    a.lb(4, 21, 1); a.sb(1, 21, 2); a.lhu(5, 21, 2); a.sh(1, 21, 0)
    a.lw(6, 22, 4); a.sw(1, 22, 4); a.lbu(7, 22, 4)  # just past the top word
    a.lw(8, 22, 0); a.lw(9, 0, 0); a.sw(1, 0, 8)
    a.lw(10, 20, 0); a.lw(11, 28, 0)                 # fault followed by a good load
    a.lw(12, 20, 0); a.add(12, 12, 1); a.sw(12, 28, 4)
    return a.finish()


def trap_misaligned_jump(rng):
    a = new()
    a.li(10, 0)
    a.la(1, "m1"); a.addi(1, 1, 2)
    a.jalr(2, 1, 0)                    # target bit 1 set: cause 0, no link
    a.addi(10, 10, 1)
    a.label("m1")
    a.la(1, "m1"); a.jalr(3, 1, 3)     # bit 0 cleared, bit 1 still set
    a.addi(10, 10, 2)
    a.word(_b(6, 0, 0, 0))             # beq x0,x0,+6: taken to a misaligned target
    a.addi(10, 10, 4)
    a.word(_b(6, 0, 0, 1))             # bne x0,x0,+6: not taken, no trap
    a.addi(10, 10, 8)
    a.word(0x0020_02EF)                # jal x5,+2
    a.addi(10, 10, 16)
    a.word(_b(-6, 10, 0, 6))           # bltu x0,x10,-6: taken, misaligned, backwards
    a.add(4, 2, 3); a.add(6, 5, 29)
    return a.finish()


def trap_mret(rng):
    a = Asm()
    a.la(31, "handler"); a.csrrw(0, "mtvec", 31)
    a.li(28, DATA)
    a.jal(0, "main")
    a.label("handler")                 # custom handler: return to a chosen address
    a.csrrs(29, "mcause", 0)
    a.csrrs(30, "mepc", 0)
    a.sw(30, 28, 0)
    a.la(30, "resume")
    a.csrrw(0, "mepc", 30)
    a.mret()
    a.sw(29, 28, 4)                    # behind MRET: wrong path
    a.label("main")
    a.li(1, 0x88)
    a.ecall()
    a.sw(1, 28, 8)                     # skipped: handler resumes elsewhere
    a.sw(1, 28, 12)
    a.label("resume")
    a.sw(1, 28, 16)
    a.la(2, "direct"); a.addi(2, 2, 3)
    a.csrrw(0, "mepc", 2)              # low bits forced to zero
    a.csrrs(3, "mepc", 0)
    a.li(4, 0x80); a.csrrs(0, "mstatus", 4)
    a.mret()                           # MRET without a trap
    a.sw(1, 28, 20)
    a.label("direct")
    a.csrrs(5, "mstatus", 0)
    a.lw(6, 28, 0)
    return a.finish()


def trap_no_younger_store(rng):
    a = new()
    a.li(1, 0x99); a.li(20, BAD_HI)
    kinds = ["ill", "ecall", "ebreak", "mis_l", "mis_s", "acc_l", "acc_s", "misj"]
    rng.shuffle(kinds)
    for i, kind in enumerate(kinds):
        if kind == "ill":
            a.word(0)
        elif kind == "ecall":
            a.ecall()
        elif kind == "ebreak":
            a.ebreak()
        elif kind == "mis_l":
            a.lw(2, 28, 1)
        elif kind == "mis_s":
            a.sw(1, 28, 2)
        elif kind == "acc_l":
            a.lw(2, 20, 0)
        elif kind == "acc_s":
            a.sw(1, 20, 0)
        else:
            a.word(0x0020_02EF)
        a.sw(29, 28, 8 * i)           # must observe the handler's x29
        a.sw(30, 28, 8 * i + 4)
        a.addi(1, 1, 1)
    return a.finish()


def trap_back_to_back(rng):
    a = new()
    a.li(20, BAD_HI); a.li(1, 5)
    a.ecall(); a.ebreak(); a.word(0); a.lw(2, 20, 0); a.sw(1, 20, 4); a.lw(2, 28, 3)
    a.sw(1, 28, 0); a.lw(3, 20, 8); a.lw(4, 28, 0); a.sw(4, 20, 0); a.sw(4, 28, 4)
    a.lw(5, 28, 4); a.ecall(); a.lw(6, 28, 4); a.add(7, 6, 5)
    return a.finish()


def trap_in_loop(rng):
    a = new()
    n = rng.randint(3, 6)
    a.li(1, n); a.li(2, 0); a.li(20, BAD_HI)
    a.label("loop")
    a.ecall()
    a.add(2, 2, 29)
    a.lw(3, 20, 0)
    a.add(2, 2, 29)
    a.sw(2, 28, 0)
    a.addi(1, 1, -1)
    a.bne(1, 0, "loop")
    a.lw(4, 28, 0)
    return a.finish()


# ----------------------------------------------------------------------
# CPU-DIR-CSR
# ----------------------------------------------------------------------
def csr_all_ops(rng):
    a = new()
    for csr in ("mscratch", "mcause", "mtval"):
        a.li(1, rng.getrandbits(32)); a.li(2, rng.getrandbits(32)); a.li(3, rng.getrandbits(32))
        a.csrrw(4, csr, 1); a.csrrs(5, csr, 2); a.csrrc(6, csr, 3); a.csrrs(7, csr, 0)
        a.csrrwi(8, csr, rng.randrange(32)); a.csrrsi(9, csr, rng.randrange(32))
        a.csrrci(10, csr, rng.randrange(32)); a.csrrs(11, csr, 0)
        a.csrrw(12, csr, 12)                           # rd == rs1
    return a.finish()


def csr_no_write(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    a.csrrw(0, "mscratch", 1)                          # rd = x0 still writes
    a.csrrs(2, "mscratch", 0); a.csrrc(3, "mscratch", 0)
    a.csrrsi(4, "mscratch", 0); a.csrrci(5, "mscratch", 0)
    a.csrrs(0, "mscratch", 0)
    a.csrrw(0, "mscratch", 0); a.csrrs(6, "mscratch", 0)   # csrw x0 writes zero
    a.csrrwi(0, "mscratch", 0); a.csrrwi(7, "mscratch", 31); a.csrrs(8, "mscratch", 0)
    return a.finish()


def csr_read_only(rng):
    a = new()
    a.li(1, rng.getrandbits(32))
    a.csrrs(2, "misa", 0); a.csrrs(3, "mhartid", 0)       # reads are legal
    a.csrrc(4, "misa", 0); a.csrrsi(5, "mhartid", 0); a.csrrci(6, "misa", 0)
    a.addi(7, 0, 5)
    a.csrrw(7, "misa", 1); a.csrrs(7, "misa", 1); a.csrrc(7, "misa", 1)   # illegal writes
    a.csrrwi(7, "misa", 0); a.csrrsi(7, "misa", 1); a.csrrci(7, "mhartid", 1)
    a.csrrw(7, "mhartid", 0); a.csrrs(7, "mhartid", 1)
    a.add(8, 7, 7)
    a.csrrs(9, "misa", 0)
    return a.finish()


def csr_unknown(rng):
    a = new()
    a.addi(7, 0, 3)
    for addr in (0x000, 0x304, 0x344, 0x302, 0x303, 0x306, 0x33F, 0x344, 0x3A0, 0x7C0,
                 0xB00, 0xC00, 0xF11, 0xF15, 0x100, 0x180, 0xFFF, 0x700, 0x380, 0x741,
                 rng.randrange(0x400, 0xF00)):
        a.csrrs(7, addr, 0)
        a.csrrw(7, addr, 7)
        a.csrrwi(0, addr, 1)
    a.add(8, 7, 7)
    return a.finish()


def csr_mstatus(rng):
    a = new()
    a.csrrs(1, "mstatus", 0)                           # reset value 0x1800
    a.li(2, 0xFFFF_FFFF); a.csrrw(3, "mstatus", 2); a.csrrs(4, "mstatus", 0)
    a.ecall()                                          # MPIE<-MIE, MIE<-0 then MRET
    a.csrrs(5, "mstatus", 0)
    a.csrrw(0, "mstatus", 0); a.csrrs(6, "mstatus", 0)
    a.ebreak(); a.csrrs(7, "mstatus", 0)
    a.csrrsi(0, "mstatus", 8); a.csrrs(8, "mstatus", 0)
    a.word(0); a.csrrs(9, "mstatus", 0)
    a.csrrci(0, "mstatus", 8); a.li(10, 0x80); a.csrrc(11, "mstatus", 10)
    a.csrrs(12, "mstatus", 0)
    a.li(13, rng.getrandbits(32)); a.csrrw(0, "mstatus", 13); a.csrrs(14, "mstatus", 0)
    return a.finish()


def csr_trap_regs(rng):
    a = new()
    a.li(20, BAD_HI)
    a.ecall();       a.csrrs(1, "mepc", 0); a.csrrs(2, "mcause", 0); a.csrrs(3, "mtval", 0)
    a.word(0xFFFF_FFFF); a.csrrs(4, "mepc", 0); a.csrrs(5, "mcause", 0); a.csrrs(6, "mtval", 0)
    a.lw(7, 20, 4);  a.csrrs(7, "mepc", 0); a.csrrs(8, "mcause", 0); a.csrrs(9, "mtval", 0)
    a.sh(7, 28, 1);  a.csrrs(10, "mcause", 0); a.csrrs(11, "mtval", 0)
    a.ebreak();      a.csrrs(12, "mcause", 0); a.csrrs(13, "mtval", 0)
    a.li(14, 0xFFFF_FFFF); a.csrrw(0, "mepc", 14); a.csrrs(15, "mepc", 0)
    a.csrrw(0, "mcause", 14); a.csrrs(16, "mcause", 0)
    a.csrrw(0, "mtval", 14); a.csrrs(17, "mtval", 0)
    return a.finish()


def csr_mtvec(rng):
    a = Asm()
    a.li(28, DATA)
    a.csrrs(1, "mtvec", 0)                             # reset value
    a.la(2, "h2"); a.addi(2, 2, 3)
    a.csrrw(3, "mtvec", 2)                             # low bits forced to zero
    a.csrrs(4, "mtvec", 0)
    a.ecall()
    a.addi(5, 0, 1)
    a.la(2, "h3"); a.csrrw(0, "mtvec", 2)
    a.ebreak()                                         # trap right behind an mtvec write
    a.addi(5, 5, 2)
    a.jal(0, "end")
    a.label("h2")
    a.addi(6, 0, 0x22)
    a.csrrs(30, "mepc", 0); a.addi(30, 30, 4); a.csrrw(0, "mepc", 30); a.mret()
    a.label("h3")
    a.addi(6, 6, 0x33)
    a.csrrs(30, "mepc", 0); a.addi(30, 30, 4); a.csrrw(0, "mepc", 30); a.mret()
    a.label("end")
    a.add(7, 6, 5)
    return a.finish()


def csr_pipeline_order(rng):
    a = new()
    a.li(1, rng.getrandbits(32)); a.li(2, rng.getrandbits(32))
    a.csrrw(0, "mscratch", 1); a.csrrw(3, "mscratch", 2); a.csrrw(4, "mscratch", 3)
    a.csrrs(5, "mscratch", 4); a.csrrc(6, "mscratch", 5); a.csrrs(7, "mscratch", 0)
    a.csrrw(0, "mepc", 1); a.ecall(); a.csrrs(8, "mepc", 0)      # trap overwrites mepc
    a.csrrw(0, "mcause", 2); a.csrrs(9, "mcause", 0)
    a.sw(9, 28, 0); a.lw(10, 28, 0); a.csrrw(11, "mtval", 10); a.csrrs(12, "mtval", 0)
    return a.finish()


DIRECTED = {
    "CPU-DIR-INT": [int_alu_rr, int_alu_imm, int_shifts, int_compare, int_lui_auipc,
                    int_branches, int_backward_loop, int_jal, int_jalr, int_x0, int_wrap,
                    int_fib],
    "CPU-DIR-MEM": [mem_word, mem_byte_lanes, mem_half_lanes, mem_sign_ext, mem_same_addr,
                    mem_boundary, mem_fence, mem_copy_loop, mem_x0, mem_mixed_sizes],
    "CPU-DIR-HAZ": [haz_ex_ex, haz_mem_wb, haz_dual_source, haz_load_use, haz_load_branch,
                    haz_load_store, haz_repeated_rd, haz_x0, haz_jalr_fwd, haz_branch_fwd,
                    haz_csr_use, haz_store_fwd],
    "CPU-DIR-TRAP": [trap_wrong_path_branch, trap_wrong_path_jal, trap_wrong_path_jalr,
                     trap_branch_load_use, trap_illegal, trap_ecall_ebreak,
                     trap_misaligned_data, trap_access_fault, trap_misaligned_jump,
                     trap_mret, trap_no_younger_store, trap_back_to_back, trap_in_loop],
    "CPU-DIR-CSR": [csr_all_ops, csr_no_write, csr_read_only, csr_unknown, csr_mstatus,
                    csr_trap_regs, csr_mtvec, csr_pipeline_order],
}


# ----------------------------------------------------------------------
# Cycle-check programs (port_timing_v1 style)
# ----------------------------------------------------------------------
def cyc_addi_stream():
    a = Asm()
    for i in range(64):
        a.addi((i % 31) + 1, 0, i + 1)
    return a.finish()


def _cyc_frame(body):
    """Straight-line program: fixed prelude, body(a), fixed tail."""
    a = Asm()
    a.li(28, DATA)
    for r in range(1, 8):
        a.addi(r, 0, r + 10)
    a.put_word(DATA, DATA + 16)
    a.put_word(DATA + 4, 0x1234_5678)
    a.put_word(DATA + 16, 0x0BAD_F00D)
    a.label("body")
    body(a)
    a.label("tail")
    for r in range(20, 24):
        a.addi(r, 0, r)
    return a.finish()


# name -> (builder(dependent: bool), producer index within body, consumer index)
def _alu_adjacent_rs1(dep):
    return lambda a: (a.addi(8, 1, 5), a.add(9, 8 if dep else 2, 3))


def _alu_adjacent_rs2(dep):
    return lambda a: (a.sub(8, 1, 2), a.xor(9, 3, 8 if dep else 2))


def _alu_one_gap(dep):
    return lambda a: (a.addi(8, 1, 5), a.addi(10, 2, 1), a.or_(9, 8 if dep else 3, 4))


def _alu_dual(dep):
    return lambda a: (a.addi(8, 1, 5), a.add(9, 8 if dep else 2, 8 if dep else 2))


def _alu_x0(dep):
    # producer "writes" x0; the consumer of x0 must not wait or see the value
    return lambda a: (a.addi(0, 1, 5), a.add(9, 0 if dep else 2, 3))


def _alu_chain(dep):
    return lambda a: (a.addi(8, 1, 5), a.add(9, 8 if dep else 1, 2),
                      a.sub(10, 9 if dep else 2, 8 if dep else 3))


CYC_ALU = {"adjacent_rs1": _alu_adjacent_rs1, "adjacent_rs2": _alu_adjacent_rs2,
           "one_gap": _alu_one_gap, "dual_source": _alu_dual, "x0_source": _alu_x0,
           "chain": _alu_chain}


def _ld_alu_rs1(dep):
    return lambda a: (a.lw(8, 28, 4), a.add(9, 8 if dep else 2, 3))


def _ld_alu_rs2(dep):
    return lambda a: (a.lw(8, 28, 4), a.sub(9, 3, 8 if dep else 2))


def _ld_store_data(dep):
    return lambda a: (a.lw(8, 28, 4), a.sw(8 if dep else 2, 28, 32))


def _ld_load_addr(dep):
    return lambda a: (a.lw(8, 28, 0), a.lw(9, 8 if dep else 28, 0))


def _ld_branch(dep):
    def body(a):
        a.lw(8, 28, 4)
        a.beq(8 if dep else 2, 0, "skip")      # not taken in both variants
        a.addi(9, 0, 1)
        a.label("skip")
        a.addi(10, 0, 2)
    return body


CYC_LOAD = {"load_alu_rs1": _ld_alu_rs1, "load_alu_rs2": _ld_alu_rs2,
            "load_store_data": _ld_store_data, "load_load_addr": _ld_load_addr,
            "load_branch": _ld_branch}


def cyc_program(kind, dep):
    builder = CYC_ALU.get(kind) or CYC_LOAD[kind]
    return _cyc_frame(builder(dep))


# ----------------------------------------------------------------------
# Random differential programs
# ----------------------------------------------------------------------
def random_program(seed, mode, units=1150):
    """mode in {'INT', 'MEM', 'TRAP'}; bounded, always terminates."""
    rng = random.Random(seed)
    a = Asm()
    a.la(31, "handler"); a.csrrw(0, "mtvec", 31)
    a.li(28, DATA + 1024)
    a.li(27, rng.choice([BAD_HI, 0x7FFF_F000, 0x9000_0000, 0x0000_1000]))
    a.jal(0, "main")
    a.label("handler")
    a.csrrs(29, "mcause", 0)
    a.csrrs(30, "mtval", 0)
    a.csrrs(30, "mepc", 0)
    a.addi(30, 30, 4)
    a.csrrw(0, "mepc", 30)
    a.mret()
    a.label("main")
    regs = list(range(1, 16))
    for r in regs:
        a.li(r, rng.choice(EDGE) if rng.random() < 0.3 else rng.getrandbits(32))
    for i in range(256):
        a.put_word(DATA + 512 + 4 * i, rng.getrandbits(32))
    recent = [1, 2]
    lbl = [0]

    def src():
        if rng.random() < 0.55:
            return rng.choice(recent)
        return rng.choice(regs + [0])

    def dst():
        r = rng.choice(regs + [0]) if rng.random() < 0.08 else rng.choice(regs)
        recent.append(r)
        del recent[0]
        return r

    def alu():
        k = rng.randrange(10)
        if k < 4:
            f3, f7 = rng.choice([(0, 0), (0, 0x20), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0),
                                 (5, 0x20), (6, 0), (7, 0)])
            s1, s2 = src(), src()
            a.op(f3, f7, dst(), s1, s2)
        elif k < 7:
            s1 = src()
            a.opi(rng.choice([0, 2, 3, 4, 6, 7]), dst(), s1, rng.randint(-2048, 2047))
        elif k < 9:
            s1 = src()
            which = rng.randrange(3)
            sh = rng.randrange(32)
            d = dst()
            (a.slli if which == 0 else a.srli if which == 1 else a.srai)(d, s1, sh)
        else:
            (a.lui if rng.random() < 0.5 else a.auipc)(dst(), rng.getrandbits(20))

    def mem_op():
        size = rng.choice([0, 0, 1, 1, 2, 2, 2])
        off = rng.randrange(-128, 128) * 4
        if size == 0:
            off += rng.randrange(4)
        elif size == 1:
            off += 2 * rng.randrange(2)
        if rng.random() < 0.5:
            f3 = size if size == 2 else size | (4 if rng.random() < 0.5 else 0)
            a.load(f3, dst(), 28, off)
        else:
            a.store(size, src(), 28, off)

    def branch():
        n = rng.randint(1, 3)
        name = f"L{lbl[0]}"; lbl[0] += 1
        a.branch(rng.choice([0, 1, 4, 5, 6, 7]), src(), src(), name)
        for _ in range(n):
            (mem_op if mode != "INT" and rng.random() < 0.4 else alu)()
        a.label(name)

    def jump():
        name = f"L{lbl[0]}"; lbl[0] += 1
        k = rng.randrange(3)
        if k == 0:
            a.jal(rng.choice([0, 16, 17]), name)
            for _ in range(rng.randint(0, 2)):
                alu()
            a.label(name)
        else:
            a.la(16, name)
            if rng.random() < 0.4:
                a.addi(16, 16, 1)               # bit 0 is cleared by JALR
            a.jalr(rng.choice([0, 16, 17]), 16, 0)
            for _ in range(rng.randint(0, 2)):
                (mem_op if mode != "INT" and rng.random() < 0.5 else alu)()
            a.label(name)

    def loop():
        name = f"L{lbl[0]}"; lbl[0] += 1
        a.addi(18, 0, rng.randint(2, 5))
        a.label(name)
        for _ in range(rng.randint(1, 4)):
            (mem_op if mode != "INT" and rng.random() < 0.4 else alu)()
        a.addi(18, 18, -1)
        a.bne(18, 0, name)

    def csr_op():
        csr = rng.choice(["mscratch", "mscratch", "mcause", "mtval", "mstatus", "mepc",
                          "misa", "mhartid", 0x344, 0x7C0])
        kind = rng.randrange(6)
        s = src()
        d = dst()
        if kind == 0:   a.csrrw(d, csr, s)
        elif kind == 1: a.csrrs(d, csr, s)
        elif kind == 2: a.csrrc(d, csr, s)
        elif kind == 3: a.csrrwi(d, csr, rng.randrange(32))
        elif kind == 4: a.csrrsi(d, csr, rng.randrange(32))
        else:           a.csrrci(d, csr, rng.randrange(32))

    def trap_op():
        k = rng.randrange(9)
        if k == 0:
            a.ecall()
        elif k == 1:
            a.ebreak()
        elif k == 2:
            a.word(rng.choice([0, 0xFFFF_FFFF, 0x0000_100F, 0x0200_0033, 0x4000_1013,
                               0x0000_3003, 0x0000_3023, 0x0000_2063, 0x1050_0073,
                               (rng.getrandbits(32) & ~3 & 0xFFFF_FFFF) | rng.randrange(3)]))
        elif k == 3:                            # misaligned load / store
            size = rng.choice([1, 2])
            off = rng.randrange(-64, 64) * 4 + (1 if size == 1 else rng.choice([1, 2, 3]))
            if rng.random() < 0.5:
                a.load(size, dst(), 28, off)
            else:
                a.store(size, src(), 28, off)
        elif k == 4:                            # access fault
            off = rng.randrange(0, 64) * 4
            if rng.random() < 0.5:
                a.load(rng.choice([0, 1, 2, 4, 5]), dst(), 27, off)
            else:
                a.store(rng.choice([0, 1, 2]), src(), 27, off)
        elif k == 5:                            # misaligned jalr target
            name = f"L{lbl[0]}"; lbl[0] += 1
            a.la(16, name); a.addi(16, 16, rng.choice([2, 3]))
            a.jalr(rng.choice([0, 17]), 16, 0)
            a.label(name)
        elif k == 6:                            # branch / jal to a misaligned target
            if rng.random() < 0.5:
                a.word(_b(rng.choice([6, 10, -6]), src(), src(), rng.choice([0, 1, 4, 5, 6, 7])))
            else:
                a.word(0x0020_006F | (rng.choice([0, 17]) << 7))
        else:
            csr_op()

    count = 0
    while count < units:
        k = rng.random()
        if k < 0.12:
            branch(); count += 2
        elif k < 0.18:
            jump(); count += 2
        elif k < 0.21:
            loop(); count += 8
        elif mode != "INT" and k < (0.55 if mode == "MEM" else 0.38):
            mem_op(); count += 1
        elif mode == "TRAP" and k < 0.52:
            trap_op(); count += 4
        else:
            alu(); count += 1
    return a.finish()
