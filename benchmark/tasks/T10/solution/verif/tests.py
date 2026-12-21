#!/usr/bin/env python3
"""Deterministic test-stream construction for the T10 bench.

build(name, seed) -> (records, cfg)
  records: ('blk', Block, gaps, scramble, nbeats) | ('rst', idle, hold) |
           ('wait', n) | ('or', kind, p1, p2)
  cfg: dict(steady=K|None, latency=bool, continuous=bool)
"""
import random
from mmlib import (MODES, Block, width, pack, pack_scale, fp_code, one_code,
                   make_block, rand_matrix, rand_scales, decode_table, SCALE_SPECIAL)

FLOAT_MODES = [2, 3, 4, 5, 6, 7, 8, 9]
STYLES = ['full', 'finite', 'mid', 'sparse', 'extreme', 'band']


def band_matrix(rng, mode):
    """Finite values over a wide exponent band that rarely overflows binary32."""
    w, kind, eb, mb, bias, _ = MODES[mode]
    if kind == 'int':
        return rand_matrix(rng, mode, 'full')
    top = (1 << eb) - 2
    hi = min(top, bias + 60) if mode == 3 else top
    return [[fp_code(mode, rng.getrandbits(1), rng.randint(0, hi), rng.getrandbits(mb))
             for _ in range(64)] for _ in range(16)]


def gen_block(rng, mode, bid, style):
    if style == 'band':
        a, b = band_matrix(rng, mode), band_matrix(rng, mode)
        if MODES[mode][5]:
            ss = rng.choice(['unit', 'near', 'special'])
            asc, bsc = pack_scale(rand_scales(rng, ss)), pack_scale(rand_scales(rng, ss))
        else:
            asc, bsc = rng.getrandbits(256), rng.getrandbits(256)
        return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)
    return make_block(rng, mode, bid, style)


# ----------------------------------------------------------------------------
# directed probes
# ----------------------------------------------------------------------------
def zero_rows():
    return [[0] * 64 for _ in range(16)]


def special_block(rng, mode, bid):
    """Ordinary finite data with a few NaN / inf / zero encodings sprinkled in."""
    w, kind, eb, mb, bias, mx = MODES[mode]
    a, b = rand_matrix(rng, mode, 'mid'), rand_matrix(rng, mode, 'mid')
    top = (1 << eb) - 1
    mm = (1 << mb) - 1
    specials = [fp_code(mode, s, top, m) for s in (0, 1) for m in (0, mm, 1 if mb > 1 else mm)]
    specials += [0, 1 << (w - 1)]
    for mat in (a, b):
        for v in range(16):
            if rng.random() < 0.5:
                for _ in range(rng.randint(1, 3)):
                    mat[v][rng.choice([0, 31, 32, 63, rng.randrange(64)])] = rng.choice(specials)
            if rng.random() < 0.15:
                mat[v] = [rng.choice([0, 1 << (w - 1)]) for _ in range(64)]   # signed zeros
    if mx:
        sa, sb = rand_scales(rng, 'near'), rand_scales(rng, 'near')
        for sc in (sa, sb):
            for v in range(16):
                if rng.random() < 0.15:
                    sc[v][rng.getrandbits(1)] = 255
        asc, bsc = pack_scale(sa), pack_scale(sb)
    else:
        asc = bsc = 0
    return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)


def cancel_block(rng, mode, bid):
    """Large opposite-sign terms that cancel exactly, plus small residual terms."""
    w, kind, eb, mb, bias, mx = MODES[mode]
    top = (1 << eb) - 2 if mode not in (4, 7, 6, 9) else (1 << eb) - 1
    a, b = zero_rows(), zero_rows()
    for c in range(16):
        for k in range(64):
            b[c][k] = fp_code(mode, 0, bias, 0) if rng.random() < 0.7 else \
                fp_code(mode, rng.getrandbits(1), rng.randint(max(0, bias - 3), min(top, bias + 3)), rng.getrandbits(mb))
    bigk = rng.sample(range(64), 8)
    for k in bigk:                      # B rows used by the big terms: same value in all columns
        code = fp_code(mode, rng.getrandbits(1), top, rng.getrandbits(mb) & ((1 << mb) - 2))
        for c in range(16):
            b[c][k] = code
    for r in range(16):
        ks = bigk[:]
        rng.shuffle(ks)
        for i in range(0, rng.choice([2, 4, 6, 8]), 2):
            x = fp_code(mode, 0, top, rng.getrandbits(mb) & ((1 << mb) - 2))
            a[r][ks[i]] = x
            a[r][ks[i + 1]] = x
        # make each pair cancel: flip the sign according to the b signs
        for i in range(0, 8, 2):
            k0, k1 = ks[i], ks[i + 1]
            if a[r][k0]:
                s0 = b[0][k0] >> (w - 1)
                s1 = b[0][k1] >> (w - 1)
                # need a0*b0 + a1*b1 = 0 -> |b0| must equal |b1|
                for c in range(16):
                    b[c][k1] = (b[c][k0] & ((1 << (w - 1)) - 1)) | (s1 << (w - 1))
                if s0 == s1:
                    a[r][k1] ^= 1 << (w - 1)
        for _ in range(rng.randint(0, 6)):   # residual terms
            k = rng.randrange(64)
            if k not in bigk:
                a[r][k] = fp_code(mode, rng.getrandbits(1), rng.randint(0, min(top, bias + 2)), rng.getrandbits(mb))
    if mx:
        sa = [[rng.choice([254, 254, 250, 127, 0, 126, 128]) for _ in range(2)] for _ in range(16)]
        sb = [[rng.choice([254, 254, 200, 127, 0]) for _ in range(2)] for _ in range(16)]
        asc, bsc = pack_scale(sa), pack_scale(sb)
    else:
        asc = bsc = 0
    return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)


def cancel_pairs_fix(blk):
    return blk


def max_block(rng, mode, bid, variant):
    """Finite/infinity boundary probes around +-MAX_F32 (modes 3, 7, 8) and
    around 2^128 (modes 6/9 via scales)."""
    w, kind, eb, mb, bias, mx = MODES[mode]
    one = fp_code(mode, 0, bias, 0)
    neg = 1 << (w - 1)
    a, b = zero_rows(), zero_rows()
    sa = [[127, 127] for _ in range(16)]
    sb = [[127, 127] for _ in range(16)]
    tiny = 1                                 # smallest positive subnormal code
    if mode == 3:
        maxterms = [fp_code(3, 0, 254, 0x7F), fp_code(3, 0, 246, 0x7F), fp_code(3, 0, 238, 0x7F)]
        huge = fp_code(3, 0, 254, 0)
        p127 = fp_code(3, 0, 254, 0)
        ulp = fp_code(3, 0, 231, 0)          # 2^104
    elif mode == 7:
        # group 0: 0xFFFF * 2^-9 * 2^121 ; group 1: 0xFF * 2^-9 * 2^113
        maxterms = None
    elif mode == 8:
        maxterms = None
    # column variants
    for c in range(16):
        for k in range(64):
            b[c][k] = one if c % 4 != 1 else (one | neg)
    if mode == 3:
        for c in range(16):
            if c % 4 >= 2:
                b[c][0] = b[c][1] = huge     # huge products at k=0,1
            if c % 8 >= 4:
                b[c][63] = tiny              # tiniest product at k=63
        def setmax(row, sign=0):
            for i, t in enumerate(maxterms):
                row[2 + i] = t | (neg if sign else 0)
        scen = variant % 2
        for r in range(16):
            row = a[r]
            q = r if scen == 0 else (r + 8) % 16
            if q == 0:
                setmax(row)
            elif q == 1:
                setmax(row); row[63] = tiny
            elif q == 2:
                setmax(row); row[63] = tiny | neg
            elif q == 3:
                setmax(row); row[0] = huge; row[1] = huge | neg
            elif q == 4:
                setmax(row); row[0] = huge; row[1] = huge | neg; row[63] = tiny
            elif q == 5:
                row[0] = huge; row[1] = huge | neg; row[5] = one
            elif q == 6:
                row[2] = p127; row[3] = p127
            elif q == 7:
                setmax(row); row[9] = ulp
            elif q == 8:
                setmax(row, 1)
            elif q == 9:
                setmax(row, 1); row[63] = tiny | neg
            elif q == 10:
                row[7] = fp_code(3, 1, 255, 0); row[2] = p127; row[3] = p127; row[4] = p127
            elif q == 11:
                row[62] = tiny; row[63] = tiny; row[20] = tiny | neg
            elif q == 12:
                setmax(row); row[40] = tiny; row[41] = tiny | neg; row[42] = tiny
            elif q == 13:
                setmax(row, 1); row[0] = huge; row[1] = huge | neg; row[63] = tiny
            elif q == 14:
                row[0] = fp_code(3, 0, 255, 0); row[1] = fp_code(3, 1, 255, 0)
            else:
                setmax(row); row[30] = fp_code(3, 0, rng.randint(1, 200), rng.getrandbits(7))
                row[31] = row[30] | neg; row[33] = fp_code(3, rng.getrandbits(1), rng.randint(0, 120), rng.getrandbits(7))
        asc = bsc = 0
    elif mode in (7, 8):
        if mode == 7:
            g0 = [fp_code(7, 0, e + 1, 7) for e in (0, 4, 8, 12)]
            g1 = [fp_code(7, 0, e + 1, 7) for e in (0, 4)]
            t0, t1 = 375, 367
        else:
            g0 = [fp_code(8, 0, 3 * i + 1, 3) for i in range(8)]
            g1 = []
            t0, t1 = 374, 127 + rng.choice([0, 1, 60, 127])
        for c in range(16):
            cs = [0, 1, 126, 127, 128, 120][c % 6] if c < 12 else 127
            sb[c] = [cs, [0, 127, 1, 126][c % 4]]
        for r in range(16):
            q = (r + variant) % 8
            row = a[r]
            for i, t in enumerate(g0):
                row[1 + 2 * i] = t
            for i, t in enumerate(g1):
                row[33 + 3 * i] = t
            if q == 1:
                row[63] = tiny                      # MAX + tiny  (when column scale allows)
            elif q == 2:
                row[63] = tiny | neg
            elif q == 3:
                for i in range(len(g0)):
                    row[1 + 2 * i] |= neg
                for i in range(len(g1)):
                    row[33 + 3 * i] |= neg
            elif q == 4:
                for i in range(len(g0)):
                    row[1 + 2 * i] |= neg
                for i in range(len(g1)):
                    row[33 + 3 * i] |= neg
                row[62] = tiny | neg
            elif q == 5:
                row[20] = g0[-1]; row[21] = g0[-1] | neg; row[50] = tiny
            elif q == 6:
                row[31] = fp_code(mode, 0, 1, 0)
            elif q == 7:
                row[0] = tiny; row[32] = tiny | neg
            # the scale of row group g is t - column scale: per row we target column r%12
            c = r % 12
            sa[r] = [max(0, min(254, t0 - sb[c][0])), max(0, min(254, t1 - sb[c][1]))]
        asc, bsc = pack_scale(sa), pack_scale(sb)
    else:
        # E2M1 with scales: sums around 2^128 / 2^127
        for r in range(16):
            for k in range(64):
                if rng.random() < 0.2:
                    a[r][k] = rng.getrandbits(4)
            for c in range(16):
                pass
            sa[r] = [rng.choice([250, 251, 252, 253, 254]), rng.choice([0, 1, 127, 254, 250])]
        for c in range(16):
            for k in range(64):
                b[c][k] = rng.choice([one, one, one | neg, 0xD, 0x7, 0x1])
            sb[c] = [rng.choice([126, 127, 128, 125, 124]), rng.choice([0, 127, 128, 126, 254])]
        asc, bsc = pack_scale(sa), pack_scale(sb)
    return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)


def int_extreme_block(rng, mode, bid, variant):
    w = width(mode)
    mn, mx_, m1 = 1 << (w - 1), (1 << (w - 1)) - 1, (1 << w) - 1
    pats = [[mn] * 64, [mx_] * 64, [m1] * 64, [1] * 64,
            [mn if k % 2 else mx_ for k in range(64)], [0] * 63 + [mn], [mx_] + [0] * 63]
    a = [list(pats[(v + variant) % len(pats)]) for v in range(16)]
    b = [list(pats[(v * 3 + variant) % len(pats)]) for v in range(16)]
    return Block(mode, bid, pack(mode, a), pack(mode, b), rng.getrandbits(256), rng.getrandbits(256))


def e2m1_all_codes_block(rng, mode, bid, variant):
    """All 16 encodings at every k position incl. k = 0, 31, 32, 63."""
    a = [[(k + v + variant) & 15 for k in range(64)] for v in range(16)]
    b = [[(k * 3 + v * 5 + variant) & 15 for k in range(64)] for v in range(16)]
    for v in range(16):
        a[v][63] = 0xF if v % 2 else 0x7
        b[v][63] = 0x7 if v % 3 else 0xF
    if MODES[mode][5]:
        sa = [[SCALE_SPECIAL[(v + variant) % 6], SCALE_SPECIAL[(v * 5 + 1 + variant) % 6]] for v in range(16)]
        sb = [[SCALE_SPECIAL[(v * 2 + variant) % 5], SCALE_SPECIAL[(v + 3) % 5]] for v in range(16)]
        asc, bsc = pack_scale(sa), pack_scale(sb)
    else:
        asc = bsc = rng.getrandbits(256)
    return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)


def distinct_block(rng, mode, bid):
    """Every row / column distinct (catches row-group or column swaps)."""
    w, kind, eb, mb, bias, mx = MODES[mode]
    if kind == 'int':
        a = [[(r + 1) if k == r else 0 for k in range(64)] for r in range(16)]
        b = [[(c + 2) if k < 16 else 0 for k in range(64)] for c in range(16)]
        return Block(mode, bid, pack(mode, a), pack(mode, b), 0, 0)
    a = [[fp_code(mode, 0, 1 + (r % 2), 0) if k == 4 * r + (r % 4) else 0 for k in range(64)] for r in range(16)]
    b = [[fp_code(mode, c % 2, 1 + (k % 3), (c >> 1) & 1) for k in range(64)] for c in range(16)]
    sa = [[120 + r, 130 - r] for r in range(16)]
    sb = [[127 + c, 110 + 2 * c] for c in range(16)]
    return Block(mode, bid, pack(mode, a), pack(mode, b), pack_scale(sa), pack_scale(sb))


def ones_block(mode, bid, last_only):
    """Public-style exact pattern: all +1 (C = 64) or a single +-1 product."""
    a, b = zero_rows(), zero_rows()
    for v in range(16):
        for k in range(64):
            if not last_only:
                a[v][k] = b[v][k] = one_code(mode)
            elif k == 63:
                a[v][k] = b[v][k] = one_code(mode, neg=bool(v & 1))
    unit = pack_scale(rand_scales(None, 'unit'))
    return Block(mode, bid, pack(mode, a), pack(mode, b), unit, unit)


def single_product_block(rng, mode, bid, variant):
    """Every C[r][c] is one product a_r * b_c (or +-k equal products), so the
    exact result is (almost always) representable and must be returned bit-exact,
    for both signs, normal and subnormal results."""
    tab = decode_table(mode)
    fin = [c for c in range(1 << width(mode)) if tab[c][0] == 'n']
    a, b = zero_rows(), zero_rows()
    reps = [1, 1, 2, 4][variant % 4]
    ks = rng.sample(range(64), reps)
    for v in range(16):
        ca, cb = rng.choice(fin), rng.choice(fin)
        for k in ks:
            a[v][k], b[v][k] = ca, cb
    if MODES[mode][5]:
        st = ['unit', 'near', 'special'][variant % 3]
        asc = pack_scale([[x if x != 255 else 127 for x in g] for g in rand_scales(rng, st)])
        bsc = pack_scale([[x if x != 255 else 127 for x in g] for g in rand_scales(rng, st)])
    else:
        asc, bsc = rng.getrandbits(256), rng.getrandbits(256)
    return Block(mode, bid, pack(mode, a), pack(mode, b), asc, bsc)


# ----------------------------------------------------------------------------
# test streams
# ----------------------------------------------------------------------------
def blk_rec(blk, gaps=None, scramble=False, nbeats=None):
    w = width(blk.mode)
    return ('blk', blk, gaps or [0] * w, scramble, w if nbeats is None else nbeats)


def build(name, seed):
    rng = random.Random(f'{name}:{seed}')
    recs = []
    cfg = dict(steady=None, latency=False, continuous=False)
    nid = [0]

    def bid():
        nid[0] += 1
        return (nid[0] * 40503 + seed) & 0xFFFF if False else nid[0]

    if name.startswith('st_m'):                      # st_m<mode> : single mode train
        mode = int(name[4:])
        n = 256 if width(mode) == 4 else 64
        for i in range(n):
            st = STYLES[i % len(STYLES)]
            if i % 16 == 7 and MODES[mode][1] == 'fp':
                blk = special_block(rng, mode, bid())
            elif i % 16 == 11 and width(mode) == 4:
                blk = e2m1_all_codes_block(rng, mode, bid(), i)
            elif i % 16 == 13 and MODES[mode][1] == 'int':
                blk = int_extreme_block(rng, mode, bid(), i)
            else:
                blk = gen_block(rng, mode, bid(), st)
            recs.append(blk_rec(blk, scramble=(i % 3 == 0)))
        cfg.update(steady=16 // width(mode), latency=True, continuous=True)
    elif name == 'mix':
        prev = None
        for i in range(512):
            if i < 40:   # force 4->16 and 16->4 transitions and all pairs early
                mode = [6, 1, 9, 3, 6, 2, 0, 9, 5, 3, 7, 6, 8, 1, 4, 9, 2, 6, 3, 9][i % 20]
            else:
                mode = rng.randrange(10)
            recs.append(blk_rec(gen_block(rng, mode, bid(), rng.choice(STYLES)), scramble=True))
        cfg.update(latency=True, continuous=True)
    elif name == 'corner':
        for mode in FLOAT_MODES:
            for i in range(10):
                recs.append(blk_rec(special_block(rng, mode, bid())))
            for i in range(10):
                recs.append(blk_rec(cancel_block(rng, mode, bid())))
            if mode in (3, 7, 8, 9, 6):
                for i in range(8):
                    recs.append(blk_rec(max_block(rng, mode, bid(), i)))
            if width(mode) == 4:
                for i in range(6):
                    recs.append(blk_rec(e2m1_all_codes_block(rng, mode, bid(), i)))
            recs.append(blk_rec(distinct_block(rng, mode, bid())))
        for mode in (0, 1):
            for i in range(8):
                recs.append(blk_rec(int_extreme_block(rng, mode, bid(), i)))
            recs.append(blk_rec(distinct_block(rng, mode, bid())))
        cfg.update(latency=True, continuous=True)
    elif name == 'bp_fp4':
        recs.append(('or', 1, 40, 32))
        for i in range(160):
            mode = 6 if (i // 8) % 2 == 0 else 9
            blk = distinct_block(rng, mode, bid()) if i % 3 == 0 else gen_block(rng, mode, bid(), rng.choice(STYLES))
            recs.append(blk_rec(blk, scramble=True))
    elif name == 'bp_rst':
        recs.append(('or', 1, 48, 32))
        for i in range(128):
            mode = rng.choice([0, 9])
            w = width(mode)
            gaps = [0] * w
            if i % 3 == 1:
                for _ in range(rng.randint(1, 2)):
                    gaps[rng.randrange(1, w)] = 1
            blk = gen_block(rng, mode, bid(), rng.choice(STYLES))
            if i in (20, 50, 80, 110):
                # reset in the middle of the input of an extra (discarded) block
                if i == 20:
                    recs.append(blk_rec(gen_block(rng, mode, bid(), 'full'), nbeats=w // 2))
                    recs.append(('rst', 0, 2))
                elif i == 50:      # during wavefront processing
                    recs.append(blk_rec(gen_block(rng, mode, bid(), 'full')))
                    recs.append(('rst', 5, 1))
                elif i == 80:      # pending output under back-pressure
                    recs.append(('or', 3, 0, 0))
                    recs.append(blk_rec(gen_block(rng, 9, bid(), 'full')))
                    recs.append(blk_rec(gen_block(rng, 0, bid(), 'full')))
                    recs.append(('rst', 45, 3))
                    recs.append(('or', 1, 48, 32))
                else:              # while rows are streaming out
                    recs.append(blk_rec(gen_block(rng, 9, bid(), 'full')))
                    recs.append(('rst', 30, 1))
            recs.append(blk_rec(blk, gaps=gaps, scramble=True))
    elif name == 'rand_bp':
        recs.append(('or', 2, rng.choice([96, 128, 200]), 0))
        for i in range(160):
            mode = rng.randrange(10)
            w = width(mode)
            gaps = [rng.choice([0, 0, 0, 1, 2]) if rng.random() < 0.3 else 0 for _ in range(w)]
            if rng.random() < 0.1:
                gaps[0] = rng.randint(1, 40)
            recs.append(blk_rec(gen_block(rng, mode, bid(), rng.choice(STYLES)), gaps=gaps, scramble=True))
            if i % 40 == 39:
                recs.append(('rst', rng.randint(0, 50), rng.randint(1, 3)))
    elif name == 'exact':
        for mode in range(10):
            recs.append(blk_rec(ones_block(mode, bid(), False)))
            recs.append(blk_rec(ones_block(mode, bid(), True)))
            for i in range(24):
                recs.append(blk_rec(single_product_block(rng, mode, bid(), i)))
        cfg.update(latency=True, continuous=True)
    elif name == 'single':
        for mode in range(10):
            recs.append(blk_rec(gen_block(rng, mode, bid(), 'mid')))
            recs.append(('wait', 100))
        cfg.update(latency=True)
    else:
        raise ValueError(name)
    return recs, cfg


ALL_TESTS = (['single'] + [f'st_m{m}' for m in range(10)] +
             ['mix', 'corner', 'exact', 'bp_fp4', 'bp_rst', 'rand_bp'])


def write_stim(recs, path, seed):
    rng = random.Random(f'scramble:{seed}')
    with open(path, 'w') as f:
        for rec in recs:
            if rec[0] == 'blk':
                _, blk, gaps, scramble, nbeats = rec
                for t in range(nbeats):
                    if t == 0 or not scramble:
                        i, m, sa, sb = blk.bid, blk.mode, blk.a_scale, blk.b_scale
                    else:
                        i, m = rng.getrandbits(16), rng.randrange(10)
                        sa, sb = rng.getrandbits(256), rng.getrandbits(256)
                    f.write(f'b {1 if t == 0 else 0} {i:x} {m:x} {gaps[t]} {sa:x} {sb:x} '
                            f'{blk.a_beats[t]:x} {blk.b_beats[t]:x}\n')
            elif rec[0] == 'rst':
                f.write(f'r {rec[1]} {rec[2]}\n')
            elif rec[0] == 'wait':
                f.write(f'w {rec[1]}\n')
            elif rec[0] == 'or':
                f.write(f'o {rec[1]} {rec[2]} {rec[3]}\n')


if __name__ == '__main__':
    import sys
    recs, _ = build(sys.argv[1], int(sys.argv[2]))
    write_stim(recs, sys.argv[3], int(sys.argv[2]))
