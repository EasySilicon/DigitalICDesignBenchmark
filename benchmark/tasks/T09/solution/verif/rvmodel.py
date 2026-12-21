"""Independent instruction-level reference model for the T09 RV32I/Zicsr subset.

Written from the task card (not from the RTL): produces the expected
retirement / trap stream, the expected serial data-bus transactions and the
final memory image for a program image.
"""

import struct

BASE = 0x8000_0000
MEM_BYTES = 256 * 1024
TOHOST = 0x8003_F000
M32 = 0xFFFF_FFFF


def sext(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def s32(value):
    return sext(value, 32)


class ModelError(Exception):
    pass


class Model:
    def __init__(self, image):
        if len(image) != MEM_BYTES:
            raise ValueError("image must be 256 KiB")
        self.mem = bytearray(image)
        self.x = [0] * 32
        self.pc = BASE
        self.mie = 0
        self.mpie = 0
        self.mtvec = BASE
        self.mscratch = 0
        self.mepc = 0
        self.mcause = 0
        self.mtval = 0
        self.tohost = 0
        self.done = False
        self.events = []      # ('C', pc, insn, rd, wdata, maddr, wstrb, mdata) / ('T', pc, cause, tval)
        self.bus = []         # (is_write, addr, wstrb, wdata, err)
        self.retired = 0
        self.traps = 0

    # -- memory -----------------------------------------------------------
    @staticmethod
    def in_image(addr):
        return BASE <= addr <= BASE + MEM_BYTES - 4

    def word(self, addr):
        off = addr - BASE
        return struct.unpack_from("<I", self.mem, off)[0]

    def bus_read(self, addr):
        """addr is word aligned; returns (err, data)."""
        if addr == TOHOST:
            self.bus.append((0, addr, 0, 0, 0))
            return 0, self.tohost
        if not self.in_image(addr):
            self.bus.append((0, addr, 0, 0, 1))
            return 1, 0
        self.bus.append((0, addr, 0, 0, 0))
        return 0, self.word(addr)

    def bus_write(self, addr, strb, data):
        if addr == TOHOST:
            self.bus.append((1, addr, strb, data, 0))
            if strb != 0xF:
                raise ModelError("partial tohost write")
            self.tohost = data
            if data != 0:
                self.done = True
            return 0
        if not self.in_image(addr):
            self.bus.append((1, addr, strb, data, 1))
            return 1
        self.bus.append((1, addr, strb, data, 0))
        off = addr - BASE
        for lane in range(4):
            if strb >> lane & 1:
                self.mem[off + lane] = (data >> (8 * lane)) & 0xFF
        return 0

    # -- CSRs -------------------------------------------------------------
    def csr_read(self, addr):
        if addr == 0x300:
            return 0x1800 | (self.mpie << 7) | (self.mie << 3)
        if addr == 0x301:
            return 0x4000_0100
        if addr == 0x305:
            return self.mtvec
        if addr == 0x340:
            return self.mscratch
        if addr == 0x341:
            return self.mepc
        if addr == 0x342:
            return self.mcause
        if addr == 0x343:
            return self.mtval
        if addr == 0xF14:
            return 0
        return None

    def csr_write(self, addr, value):
        if addr == 0x300:
            self.mie = (value >> 3) & 1
            self.mpie = (value >> 7) & 1
        elif addr == 0x305:
            self.mtvec = value & ~3 & M32
        elif addr == 0x340:
            self.mscratch = value
        elif addr == 0x341:
            self.mepc = value & ~3 & M32
        elif addr == 0x342:
            self.mcause = value
        elif addr == 0x343:
            self.mtval = value
        else:
            raise ModelError("write to unsupported CSR")

    # -- execution --------------------------------------------------------
    def trap(self, cause, tval):
        self.events.append(("T", self.pc, cause, tval & M32))
        self.traps += 1
        self.mepc = self.pc
        self.mcause = cause
        self.mtval = tval & M32
        self.mpie = self.mie
        self.mie = 0
        self.pc = self.mtvec

    def retire(self, insn, rd=0, value=0, maddr=0, strb=0, mdata=0, next_pc=None):
        value &= M32
        if rd:
            self.x[rd] = value
        else:
            value = 0
        self.events.append(("C", self.pc, insn, rd, value, maddr, strb, mdata))
        self.retired += 1
        self.pc = (self.pc + 4) & M32 if next_pc is None else next_pc

    def step(self):
        pc = self.pc
        if pc & 3 or not self.in_image(pc):
            raise ModelError(f"fetch outside image pc={pc:#x}")
        insn = self.word(pc)
        opc = insn & 0x7F
        rd = (insn >> 7) & 31
        f3 = (insn >> 12) & 7
        rs1 = (insn >> 15) & 31
        rs2 = (insn >> 20) & 31
        f7 = insn >> 25
        a = self.x[rs1]
        b = self.x[rs2]
        imm_i = sext(insn >> 20, 12)

        def illegal():
            self.trap(2, insn)

        if insn & 3 != 3:
            return illegal()
        if opc == 0x37:
            return self.retire(insn, rd, insn & 0xFFFFF000)
        if opc == 0x17:
            return self.retire(insn, rd, pc + (insn & 0xFFFFF000))
        if opc == 0x6F:
            imm = sext(((insn >> 31) << 20) | (((insn >> 12) & 0xFF) << 12) |
                       (((insn >> 20) & 1) << 11) | (((insn >> 21) & 0x3FF) << 1), 21)
            target = (pc + imm) & M32
            if target & 3:
                return self.trap(0, target)
            return self.retire(insn, rd, pc + 4, next_pc=target)
        if opc == 0x67:
            if f3 != 0:
                return illegal()
            target = (a + imm_i) & M32 & ~1
            if target & 3:
                return self.trap(0, target)
            return self.retire(insn, rd, pc + 4, next_pc=target)
        if opc == 0x63:
            if f3 in (2, 3):
                return illegal()
            taken = {0: a == b, 1: a != b, 4: s32(a) < s32(b), 5: s32(a) >= s32(b),
                     6: a < b, 7: a >= b}[f3]
            imm = sext(((insn >> 31) << 12) | (((insn >> 7) & 1) << 11) |
                       (((insn >> 25) & 0x3F) << 5) | (((insn >> 8) & 0xF) << 1), 13)
            target = (pc + imm) & M32
            if taken:
                if target & 3:
                    return self.trap(0, target)
                return self.retire(insn, next_pc=target)
            return self.retire(insn)
        if opc == 0x03:
            if f3 not in (0, 1, 2, 4, 5):
                return illegal()
            addr = (a + imm_i) & M32
            size = 1 << (f3 & 3)
            if addr & (size - 1):
                return self.trap(4, addr)
            err, word = self.bus_read(addr & ~3)
            if err:
                return self.trap(5, addr)
            value = (word >> (8 * (addr & 3))) & ((1 << (8 * size)) - 1)
            if not f3 & 4:
                value = sext(value, 8 * size) & M32
            return self.retire(insn, rd, value)
        if opc == 0x23:
            if f3 not in (0, 1, 2):
                return illegal()
            imm = sext(((insn >> 25) << 5) | ((insn >> 7) & 31), 12)
            addr = (a + imm) & M32
            size = 1 << f3
            if addr & (size - 1):
                return self.trap(6, addr)
            lane = addr & 3
            strb = ((1 << size) - 1) << lane
            data = ((b & ((1 << (8 * size)) - 1)) << (8 * lane)) & M32
            if self.bus_write(addr & ~3, strb, data):
                return self.trap(7, addr)
            return self.retire(insn, 0, 0, addr & ~3, strb, data)
        if opc in (0x13, 0x33):
            is_imm = opc == 0x13
            if is_imm:
                if f3 == 1 and f7 != 0:
                    return illegal()
                if f3 == 5 and f7 not in (0, 0x20):
                    return illegal()
                rhs = imm_i & M32
                sub = False
                arith = f3 == 5 and f7 == 0x20
            else:
                if not (f7 == 0 or (f7 == 0x20 and f3 in (0, 5))):
                    return illegal()
                rhs = b
                sub = f7 == 0x20 and f3 == 0
                arith = f7 == 0x20 and f3 == 5
            sh = rhs & 31
            if f3 == 0:
                value = a - rhs if sub else a + rhs
            elif f3 == 1:
                value = a << sh
            elif f3 == 2:
                value = int(s32(a) < s32(rhs))
            elif f3 == 3:
                value = int(a < rhs)
            elif f3 == 4:
                value = a ^ rhs
            elif f3 == 5:
                value = (s32(a) >> sh) if arith else (a >> sh)
            elif f3 == 6:
                value = a | rhs
            else:
                value = a & rhs
            return self.retire(insn, rd, value)
        if opc == 0x0F:
            if f3 != 0:
                return illegal()
            return self.retire(insn)
        if opc == 0x73:
            if f3 == 0:
                if insn == 0x0000_0073:
                    return self.trap(11, 0)
                if insn == 0x0010_0073:
                    return self.trap(3, 0)
                if insn == 0x3020_0073:
                    target = self.mepc
                    self.mie = self.mpie
                    self.mpie = 1
                    return self.retire(insn, next_pc=target)
                return illegal()
            if f3 == 4:
                return illegal()
            addr = insn >> 20
            old = self.csr_read(addr)
            if old is None:
                return illegal()
            src = rs1 if f3 & 4 else a
            op = f3 & 3
            writes = op == 1 or rs1 != 0
            if writes and addr in (0x301, 0xF14):
                return illegal()
            if writes:
                new = src if op == 1 else (old | src) if op == 2 else (old & ~src & M32)
                self.csr_write(addr, new & M32)
            return self.retire(insn, rd, old)
        return illegal()

    def run(self, max_steps=2_000_000):
        steps = 0
        while not self.done:
            if steps >= max_steps:
                raise ModelError("model step limit")
            self.step()
            steps += 1
        return steps
