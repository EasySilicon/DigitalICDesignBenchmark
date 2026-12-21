"""Tiny label-resolving RV32I/Zicsr assembler used by the T09 self-checks."""

import struct

BASE = 0x8000_0000
MEM_BYTES = 256 * 1024
TOHOST = 0x8003_F000
M32 = 0xFFFF_FFFF

CSR = dict(mstatus=0x300, misa=0x301, mtvec=0x305, mscratch=0x340, mepc=0x341,
           mcause=0x342, mtval=0x343, mhartid=0xF14)


def _r(f7, rs2, rs1, f3, rd, opc):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opc


def _i(imm, rs1, f3, rd, opc):
    if not -2048 <= imm <= 2047:
        raise ValueError(f"I immediate out of range: {imm}")
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opc


def _s(imm, rs2, rs1, f3, opc=0x23):
    if not -2048 <= imm <= 2047:
        raise ValueError(f"S immediate out of range: {imm}")
    imm &= 0xFFF
    return ((imm >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((imm & 31) << 7) | opc


def _b(off, rs2, rs1, f3):
    if off % 2 or not -4096 <= off <= 4094:
        raise ValueError(f"branch offset out of range: {off}")
    v = off & 0x1FFF
    return (((v >> 12) & 1) << 31) | (((v >> 5) & 0x3F) << 25) | (rs2 << 20) | (rs1 << 15) | \
        (f3 << 12) | (((v >> 1) & 0xF) << 8) | (((v >> 11) & 1) << 7) | 0x63


def _j(off, rd):
    if off % 2 or not -(1 << 20) <= off < (1 << 20):
        raise ValueError(f"jal offset out of range: {off}")
    v = off & 0x1FFFFF
    return (((v >> 20) & 1) << 31) | (((v >> 1) & 0x3FF) << 21) | (((v >> 11) & 1) << 20) | \
        (((v >> 12) & 0xFF) << 12) | (rd << 7) | 0x6F


class Asm:
    """Emit words at BASE; items may be ints or callables resolved at link time."""

    def __init__(self):
        self.items = []
        self.labels = {}
        self.data = {}       # absolute address -> word

    # -- infrastructure
    @property
    def pc(self):
        return BASE + 4 * len(self.items)

    def label(self, name):
        if name in self.labels:
            raise ValueError(f"duplicate label {name}")
        self.labels[name] = self.pc
        return self

    def word(self, value):
        self.items.append(value & M32)
        return self

    def _rel(self, fn, target):
        here = self.pc
        if isinstance(target, str):
            self.items.append(lambda: fn(self.labels[target] - here))
        else:
            self.items.append(fn(target))
        return self

    def org(self, addr):
        index = (addr - BASE) // 4
        if index < len(self.items):
            raise ValueError("org moves backwards")
        while len(self.items) < index:
            self.items.append(0)       # all-zero word: illegal instruction
        return self

    def put_word(self, addr, value):
        self.data[addr] = value & M32

    def image(self):
        img = bytearray(MEM_BYTES)
        for index, item in enumerate(self.items):
            value = item() if callable(item) else item
            struct.pack_into("<I", img, 4 * index, value & M32)
        for addr, value in self.data.items():
            struct.pack_into("<I", img, addr - BASE, value)
        return img

    # -- RV32I
    def lui(self, rd, imm20):   return self.word(((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x37)
    def auipc(self, rd, imm20): return self.word(((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x17)
    def jal(self, rd, target):  return self._rel(lambda off: _j(off, rd), target)
    def jalr(self, rd, rs1, imm=0): return self.word(_i(imm, rs1, 0, rd, 0x67))

    def beq(self, a, b, t):  return self._rel(lambda off: _b(off, b, a, 0), t)
    def bne(self, a, b, t):  return self._rel(lambda off: _b(off, b, a, 1), t)
    def blt(self, a, b, t):  return self._rel(lambda off: _b(off, b, a, 4), t)
    def bge(self, a, b, t):  return self._rel(lambda off: _b(off, b, a, 5), t)
    def bltu(self, a, b, t): return self._rel(lambda off: _b(off, b, a, 6), t)
    def bgeu(self, a, b, t): return self._rel(lambda off: _b(off, b, a, 7), t)

    def branch(self, f3, a, b, t): return self._rel(lambda off: _b(off, b, a, f3), t)

    def lb(self, rd, rs1, imm=0):  return self.word(_i(imm, rs1, 0, rd, 0x03))
    def lh(self, rd, rs1, imm=0):  return self.word(_i(imm, rs1, 1, rd, 0x03))
    def lw(self, rd, rs1, imm=0):  return self.word(_i(imm, rs1, 2, rd, 0x03))
    def lbu(self, rd, rs1, imm=0): return self.word(_i(imm, rs1, 4, rd, 0x03))
    def lhu(self, rd, rs1, imm=0): return self.word(_i(imm, rs1, 5, rd, 0x03))
    def load(self, f3, rd, rs1, imm=0): return self.word(_i(imm, rs1, f3, rd, 0x03))
    def sb(self, rs2, rs1, imm=0): return self.word(_s(imm, rs2, rs1, 0))
    def sh(self, rs2, rs1, imm=0): return self.word(_s(imm, rs2, rs1, 1))
    def sw(self, rs2, rs1, imm=0): return self.word(_s(imm, rs2, rs1, 2))
    def store(self, f3, rs2, rs1, imm=0): return self.word(_s(imm, rs2, rs1, f3))

    def opi(self, f3, rd, rs1, imm): return self.word(_i(imm, rs1, f3, rd, 0x13))
    def addi(self, rd, rs1, imm):  return self.opi(0, rd, rs1, imm)
    def slti(self, rd, rs1, imm):  return self.opi(2, rd, rs1, imm)
    def sltiu(self, rd, rs1, imm): return self.opi(3, rd, rs1, imm)
    def xori(self, rd, rs1, imm):  return self.opi(4, rd, rs1, imm)
    def ori(self, rd, rs1, imm):   return self.opi(6, rd, rs1, imm)
    def andi(self, rd, rs1, imm):  return self.opi(7, rd, rs1, imm)
    def slli(self, rd, rs1, sh):   return self.word(_r(0, sh, rs1, 1, rd, 0x13))
    def srli(self, rd, rs1, sh):   return self.word(_r(0, sh, rs1, 5, rd, 0x13))
    def srai(self, rd, rs1, sh):   return self.word(_r(0x20, sh, rs1, 5, rd, 0x13))

    def op(self, f3, f7, rd, rs1, rs2): return self.word(_r(f7, rs2, rs1, f3, rd, 0x33))
    def add(self, rd, a, b):  return self.op(0, 0, rd, a, b)
    def sub(self, rd, a, b):  return self.op(0, 0x20, rd, a, b)
    def sll(self, rd, a, b):  return self.op(1, 0, rd, a, b)
    def slt(self, rd, a, b):  return self.op(2, 0, rd, a, b)
    def sltu(self, rd, a, b): return self.op(3, 0, rd, a, b)
    def xor(self, rd, a, b):  return self.op(4, 0, rd, a, b)
    def srl(self, rd, a, b):  return self.op(5, 0, rd, a, b)
    def sra(self, rd, a, b):  return self.op(5, 0x20, rd, a, b)
    def or_(self, rd, a, b):  return self.op(6, 0, rd, a, b)
    def and_(self, rd, a, b): return self.op(7, 0, rd, a, b)

    def fence(self, pred=0xF, succ=0xF): return self.word((pred << 24) | (succ << 20) | 0x0F)
    def fence_i(self): return self.word(0x0000_100F)
    def ecall(self):   return self.word(0x0000_0073)
    def ebreak(self):  return self.word(0x0010_0073)
    def mret(self):    return self.word(0x3020_0073)
    def nop(self):     return self.addi(0, 0, 0)

    def _csrn(self, csr): return CSR[csr] if isinstance(csr, str) else csr
    def csrrw(self, rd, csr, rs1):   return self.word((self._csrn(csr) << 20) | (rs1 << 15) | (1 << 12) | (rd << 7) | 0x73)
    def csrrs(self, rd, csr, rs1):   return self.word((self._csrn(csr) << 20) | (rs1 << 15) | (2 << 12) | (rd << 7) | 0x73)
    def csrrc(self, rd, csr, rs1):   return self.word((self._csrn(csr) << 20) | (rs1 << 15) | (3 << 12) | (rd << 7) | 0x73)
    def csrrwi(self, rd, csr, imm):  return self.word((self._csrn(csr) << 20) | (imm << 15) | (5 << 12) | (rd << 7) | 0x73)
    def csrrsi(self, rd, csr, imm):  return self.word((self._csrn(csr) << 20) | (imm << 15) | (6 << 12) | (rd << 7) | 0x73)
    def csrrci(self, rd, csr, imm):  return self.word((self._csrn(csr) << 20) | (imm << 15) | (7 << 12) | (rd << 7) | 0x73)

    # -- pseudo instructions
    def li(self, rd, value):
        value &= M32
        lo = value & 0xFFF
        if lo >= 0x800:
            lo -= 0x1000
        hi = ((value - lo) >> 12) & 0xFFFFF
        if hi:
            self.lui(rd, hi)
            if lo:
                self.addi(rd, rd, lo)
        else:
            self.addi(rd, 0, lo)
        return self

    def la(self, rd, target):
        """Load the address of a label (fixed two-instruction form)."""
        self.items.append(lambda: ((((self.labels[target] + 0x800) >> 12) & 0xFFFFF) << 12) | (rd << 7) | 0x37)
        self.items.append(lambda: _i(((self.labels[target] & 0xFFF) ^ 0x800) - 0x800, rd, 0, rd, 0x13))
        return self

    def finish(self, value=1, scratch=(30, 31)):
        """Write `value` to tohost and park."""
        t0, t1 = scratch
        self.li(t1, TOHOST)
        self.li(t0, value)
        self.sw(t0, t1, 0)
        self.jal(0, 0)
        return self
