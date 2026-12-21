#!/usr/bin/env python3
"""Independent exact-integer reference model, stimulus helpers and log checker
for the T10 systolic matmul.  Written from the task specification; the public
oracle (benchmark/tasks/T10/public/matmul_oracle.py) is only used as an optional
cross-check on a sample of blocks."""
import random

# mode: (element width, kind, exponent bits, mantissa bits, bias, mx)
MODES = {
    0: (8, 'int', 0, 0, 0, False), 1: (16, 'int', 0, 0, 0, False),
    2: (16, 'fp', 5, 10, 15, False), 3: (16, 'fp', 8, 7, 127, False),
    4: (8, 'fp', 4, 3, 7, False), 5: (8, 'fp', 5, 2, 15, False),
    6: (4, 'fp', 2, 1, 1, False), 7: (8, 'fp', 4, 3, 7, True),
    8: (8, 'fp', 5, 2, 15, True), 9: (4, 'fp', 2, 1, 1, True),
}
OFF = 700                      # all exact values are integers times 2^-OFF
MAXF32 = ((1 << 24) - 1) << (104 + OFF)
GDEN = (1 << 24) - 128         # gamma(128) = 128 / GDEN
TINY = 129 << (OFF - 149)

NAN, PINF, NINF = 'nan', '+inf', '-inf'


def width(mode):
    return MODES[mode][0]


_tables = {}


def decode_table(mode):
    """code -> ('n', mantissa(int, signed), exp2) | NAN | PINF | NINF"""
    if mode in _tables:
        return _tables[mode]
    w, kind, eb, mb, bias, _ = MODES[mode]
    tab = []
    for raw in range(1 << w):
        if kind == 'int':
            tab.append(('n', raw - (1 << w) if raw >> (w - 1) else raw, 0))
            continue
        sign = -1 if raw >> (w - 1) else 1
        man = raw & ((1 << mb) - 1)
        exp = (raw >> mb) & ((1 << eb) - 1)
        top = (1 << eb) - 1
        if mode in (4, 7) and exp == top and man == (1 << mb) - 1:
            tab.append(NAN)
        elif mode in (2, 3, 5, 8) and exp == top:
            tab.append(NAN if man else (NINF if sign < 0 else PINF))
        elif exp == 0:
            tab.append(('n', sign * man, 1 - bias - mb))
        else:
            tab.append(('n', sign * ((1 << mb) + man), exp - bias - mb))
    _tables[mode] = tab
    return tab


class Block:
    """One command: mode, id, scales and w beats of A and B (1024-bit ints)."""

    def __init__(self, mode, bid, a_beats, b_beats, a_scale=0, b_scale=0):
        self.mode, self.bid = mode, bid
        self.a_beats, self.b_beats = a_beats, b_beats
        self.a_scale, self.b_scale = a_scale, b_scale

    def vectors(self):
        """Return (arows, bcols): 16 lists of 64 decoded elements each."""
        mode = self.mode
        w, kind, _, _, _, mx = MODES[mode]
        lanes = 64 // w
        tab = decode_table(mode)
        mask = (1 << w) - 1
        out = []
        for beats, scale in ((self.a_beats, self.a_scale), (self.b_beats, self.b_scale)):
            vecs = []
            for v in range(16):
                el = []
                for k in range(64):
                    t, j = divmod(k, lanes)
                    raw = (beats[t] >> (w * (v * lanes + j))) & mask
                    d = tab[raw]
                    if mx:
                        code = (scale >> (8 * (2 * v + k // 32))) & 0xFF
                        if code == 255:
                            d = NAN
                        elif d.__class__ is tuple:
                            d = ('n', d[1], d[2] + code - 127)
                    el.append(d)
                vecs.append(el)
            out.append(vecs)
        return out

    def expected(self):
        """16x16 list of (cls, exact_scaled_sum, abs_scaled_sum)."""
        arows, bcols = self.vectors()
        res = []
        for r in range(16):
            ar = arows[r]
            row = []
            for c in range(16):
                bc = bcols[c]
                s = 0
                sabs = 0
                nan = pinf = ninf = False
                for k in range(64):
                    a = ar[k]
                    b = bc[k]
                    if a.__class__ is tuple and b.__class__ is tuple:
                        m = a[1] * b[1]
                        if m:
                            m <<= (a[2] + b[2] + OFF)
                            s += m
                            sabs += m if m > 0 else -m
                    elif a == NAN or b == NAN:
                        nan = True
                    else:
                        # at least one infinity
                        if a.__class__ is tuple:
                            if a[1] == 0:
                                nan = True
                                continue
                            sa = -1 if a[1] < 0 else 1
                        else:
                            sa = -1 if a == NINF else 1
                        if b.__class__ is tuple:
                            if b[1] == 0:
                                nan = True
                                continue
                            sb = -1 if b[1] < 0 else 1
                        else:
                            sb = -1 if b == NINF else 1
                        if sa * sb < 0:
                            ninf = True
                        else:
                            pinf = True
                if nan or (pinf and ninf):
                    row.append((NAN, 0, 0))
                elif pinf:
                    row.append((PINF, 0, 0))
                elif ninf:
                    row.append((NINF, 0, 0))
                elif s > MAXF32:
                    row.append((PINF, s, sabs))
                elif s < -MAXF32:
                    row.append((NINF, s, sabs))
                else:
                    row.append(('fin', s, sabs))
            res.append(row)
        return res


def check_lane(mode, lane, exp):
    """Compare one 64-bit output lane with the expectation; return error or None."""
    cls, s, sabs = exp
    if MODES[mode][1] == 'int':
        val = lane - (1 << 64) if lane >> 63 else lane
        want = s >> OFF
        return None if val == want else f'int got {val} expected {want}'
    if lane >> 32:
        return f'upper 32 bits not zero: {lane:016x}'
    sign = -1 if lane >> 31 else 1
    e = (lane >> 23) & 0xFF
    m = lane & 0x7FFFFF
    if cls == NAN:
        return None if (e == 255 and m and (lane >> 22) & 1) else f'expected qNaN got {lane:08x}'
    if cls in (PINF, NINF):
        ok = e == 255 and m == 0 and (sign < 0) == (cls == NINF)
        return None if ok else f'expected {cls} got {lane:08x}'
    if e == 255:
        return f'expected finite got {lane:08x}'
    d = sign * m << (OFF - 149) if e == 0 else sign * ((1 << 23) + m) << (e - 150 + OFF)
    if abs(d - s) * GDEN > 128 * sabs + TINY * GDEN:
        return f'finite error too large got {lane:08x} exact*2^{OFF}={s}'
    # Design-specific strict rule (stronger than the specification bound): the
    # result is the exact sum truncated toward zero, hence bit-exact whenever
    # the exact sum is representable in binary32 (e.g. -1.0 must be bf800000).
    ulp = 1 << (OFF - 149) if e <= 1 else 1 << (e - 150 + OFF)
    if not (abs(d) <= abs(s) < abs(d) + ulp) or (s != 0 and (sign < 0) != (s < 0)) \
            or (s == 0 and sign < 0):
        return f'not the truncated exact sum: got {lane:08x} exact*2^{OFF}={s}'
    return None


# ----------------------------------------------------------------------------
# element encoders
# ----------------------------------------------------------------------------
def fp_code(mode, sign, exp_field, man):
    w, _, eb, mb, _, _ = MODES[mode]
    return (sign << (w - 1)) | (exp_field << mb) | man


def one_code(mode, neg=False):
    """Encoding of +1 / -1 in the given mode."""
    w, kind, eb, mb, bias, _ = MODES[mode]
    if kind == 'int':
        return ((-1 if neg else 1) & ((1 << w) - 1))
    return fp_code(mode, 1 if neg else 0, bias, 0)


def pack(mode, rows):
    """rows: 16 vectors x 64 element codes -> list of w 1024-bit beats."""
    w = width(mode)
    lanes = 64 // w
    beats = []
    for t in range(w):
        x = 0
        for v in range(16):
            for j in range(lanes):
                x |= (rows[v][t * lanes + j] & ((1 << w) - 1)) << (w * (v * lanes + j))
        beats.append(x)
    return beats


def pack_scale(codes):
    """codes[v][g] for 16 vectors, 2 groups."""
    x = 0
    for v in range(16):
        for g in range(2):
            x |= (codes[v][g] & 0xFF) << (8 * (2 * v + g))
    return x


SCALE_SPECIAL = [0, 126, 127, 128, 254, 255]


def rand_scales(rng, style):
    if style == 'unit':
        return [[127, 127] for _ in range(16)]
    if style == 'special':
        return [[rng.choice(SCALE_SPECIAL[:-1] if rng.random() < 0.9 else SCALE_SPECIAL)
                 for _ in range(2)] for _ in range(16)]
    if style == 'near':
        return [[rng.randint(110, 144) for _ in range(2)] for _ in range(16)]
    if style == 'full':
        return [[rng.randint(0, 254) if rng.random() < 0.97 else 255 for _ in range(2)]
                for _ in range(16)]
    raise ValueError(style)


def rand_matrix(rng, mode, style):
    """16 x 64 element codes."""
    w, kind, eb, mb, bias, _ = MODES[mode]
    full = (1 << w) - 1
    rows = []
    for _ in range(16):
        if style == 'full':
            row = [rng.getrandbits(w) for _ in range(64)]
        elif style == 'sparse':
            row = [rng.getrandbits(w) if rng.random() < 0.15 else 0 for _ in range(64)]
        elif style == 'extreme':
            if kind == 'int':
                ch = [1 << (w - 1), (1 << (w - 1)) - 1, full, 0, 1]
            else:
                top = (1 << eb) - 1
                mm = (1 << mb) - 1
                ch = [fp_code(mode, s, e, m) for s in (0, 1) for e in (0, 1, top - 1, top)
                      for m in (0, 1, mm)]
            row = [rng.choice(ch) for _ in range(64)]
        elif style == 'finite':
            # finite values only (no nan / inf encodings)
            row = []
            tab = decode_table(mode)
            for _ in range(64):
                while True:
                    x = rng.getrandbits(w)
                    if tab[x].__class__ is tuple:
                        break
                row.append(x)
        elif style == 'mid':
            # moderate exponents around the bias (ordinary numbers)
            row = []
            for _ in range(64):
                if kind == 'int':
                    row.append(rng.getrandbits(w))
                else:
                    lo = max(1, bias - 6)
                    hi = min((1 << eb) - 2, bias + 6)
                    row.append(fp_code(mode, rng.getrandbits(1), rng.randint(lo, hi),
                                       rng.getrandbits(mb)))
        else:
            raise ValueError(style)
        rows.append(row)
    return rows


def make_block(rng, mode, bid, style='full', scale_style=None):
    a = rand_matrix(rng, mode, style)
    b = rand_matrix(rng, mode, style)
    if MODES[mode][5]:
        ss = scale_style or rng.choice(['unit', 'special', 'near', 'full'])
        asc, bsc = pack_scale(rand_scales(rng, ss)), pack_scale(rand_scales(rng, ss))
    else:
        asc, bsc = rng.getrandbits(256), rng.getrandbits(256)   # must be ignored
    return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)
