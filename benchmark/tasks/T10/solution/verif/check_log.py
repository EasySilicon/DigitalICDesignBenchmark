#!/usr/bin/env python3
"""Scoreboard: checks a tb_mm event log against the independent exact model.

usage: check_log.py <test> <seed> <log> [--oracle N]
Exit status 0 only if every check passes.
"""
import sys
import os
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mmlib import MODES, width, check_lane
import tests as T


def _expected(blk):
    return blk.expected()


def oracle_check(blk, rows):
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(here, '..', 'benchmark', 'tasks', 'T10', 'public'))
    import matmul_oracle as O
    return O.check_output(blk.a_beats, blk.b_beats, blk.a_scale, blk.b_scale, blk.mode, rows)


def _oracle_job(args):
    return oracle_check(*args)


def main():
    name, seed, logp = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    n_oracle = int(sys.argv[sys.argv.index('--oracle') + 1]) if '--oracle' in sys.argv else 0
    if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'benchmark',
                                       'tasks', 'T10', 'public', 'matmul_oracle.py')):
        n_oracle = 0          # optional cross-check; the independent model is authoritative
    recs, cfg = T.build(name, seed)
    errs = []

    def err(msg):
        if len(errs) < 40:
            errs.append(msg)
        else:
            errs.append(None)

    # ---------------- parse log ----------------
    cyc = {}          # cycle -> (in_valid, in_ready, out_valid, out_ready)
    events = []       # in file order
    end = None
    with open(logp) as f:
        for line in f:
            p = line.split()
            if not p:
                continue
            if p[0] == 'C':
                cyc[int(p[1])] = (int(p[2]), int(p[3]), int(p[4]), int(p[5]))
            elif p[0] == 'I':
                events.append(('I', int(p[1]), int(p[2]), int(p[3], 16), int(p[4], 16)))
            elif p[0] == 'O':
                events.append(('O', int(p[1]), int(p[2]), int(p[3], 16), int(p[4]), int(p[5], 16)))
            elif p[0] == 'R':
                events.append(('R', int(p[1])))
            elif p[0] == 'E':
                err('bench: ' + line.strip())
            elif p[0] == 'END':
                end = (int(p[1]), int(p[2]))
    if end is None:
        err('log has no END record (simulation did not finish)')

    # ---------------- reconstruct accepted blocks ----------------
    accepts = [e for e in events if e[0] == 'I']
    resets = [e[1] for e in events if e[0] == 'R']
    ai = 0
    ri = 0
    blocks = []       # dict(blk, first, last, complete, epoch)
    epoch = 0
    for rec in recs:
        if rec[0] == 'blk':
            _, blk, gaps, scramble, nbeats = rec
            cycs = []
            for t in range(nbeats):
                if ai >= len(accepts):
                    err(f'block {blk.bid}: beat {t} never accepted')
                    break
                e = accepts[ai]
                ai += 1
                if e[2] != (1 if t == 0 else 0):
                    err(f'block {blk.bid}: start flag mismatch at beat {t}')
                cycs.append(e[1])
            if len(cycs) == nbeats:
                blocks.append(dict(blk=blk, first=cycs[0], last=cycs[-1], cycs=cycs,
                                   complete=(nbeats == width(blk.mode)), epoch=epoch,
                                   rows=[None] * 16, rowcyc=[None] * 16, nxt=0))
        elif rec[0] == 'rst':
            if ri >= len(resets):
                err('missing reset marker')
            ri += 1
            epoch += 1
    if ai != len(accepts):
        err(f'{len(accepts) - ai} unexpected accepted beats')
    # reset cycle per epoch boundary: R record carries the cycle counter value
    by_id = {}
    for b in blocks:
        if b['blk'].bid in by_id:
            err('test bug: duplicate id')
        by_id[b['blk'].bid] = b

    # ---------------- outputs: ids, order, epochs ----------------
    cur_epoch = 0
    for e in events:
        if e[0] == 'R':
            cur_epoch += 1
        elif e[0] == 'O':
            _, c, slot, bid, row, data = e
            b = by_id.get(bid)
            if b is None or not b['complete']:
                err(f'cycle {c}: output for unknown/incomplete block id {bid:#x}')
                continue
            if b['epoch'] != cur_epoch:
                err(f'cycle {c}: block {bid:#x} of epoch {b["epoch"]} emitted after reset')
                continue
            if c <= b['last']:
                err(f'cycle {c}: block {bid:#x} row {row} before its last input beat')
            if row != b['nxt']:
                err(f'cycle {c}: block {bid:#x} row {row}, expected row {b["nxt"]}')
                continue
            b['rows'][row] = data
            b['rowcyc'][row] = c
            b['nxt'] += 1
    last_epoch = epoch
    for b in blocks:
        if b['complete'] and b['epoch'] == last_epoch and b['nxt'] != 16:
            err(f'block {b["blk"].bid:#x}: only {b["nxt"]} rows delivered')

    # ---------------- numerics ----------------
    todo = [b for b in blocks if b['complete'] and b['nxt'] > 0]
    with Pool(min(16, os.cpu_count() or 1)) as pool:
        exps = pool.map(_expected, [b['blk'] for b in todo], chunksize=4)
        nchk = 0
        stats = {}
        for b, exp in zip(todo, exps):
            blk = b['blk']
            for r in range(b['nxt']):
                for c in range(16):
                    lane = (b['rows'][r] >> (64 * c)) & ((1 << 64) - 1)
                    m = check_lane(blk.mode, lane, exp[r][c])
                    stats[exp[r][c][0]] = stats.get(exp[r][c][0], 0) + 1
                    nchk += 1
                    if m:
                        err(f'block {blk.bid:#x} mode {blk.mode} C[{r}][{c}] '
                            f'(out cycle {b["rowcyc"][r]}): {m}')
        # optional cross-check against the public oracle
        full = [b for b in todo if b['nxt'] == 16]
        step = max(1, len(full) // n_oracle) if n_oracle else 0
        sample = full[::step][:n_oracle] if n_oracle else []
        res = pool.map(_oracle_job, [(b['blk'], b['rows']) for b in sample], chunksize=1)
        for b, r in zip(sample, res):
            for m in r[:5]:
                err(f'public oracle: block {b["blk"].bid:#x} mode {b["blk"].mode}: {m}')

    # ---------------- protocol / timing ----------------
    # in_ready must stay high inside a block
    for b in blocks:
        for c in range(b['first'] + 1, b['last'] + 1):
            if c in cyc and cyc[c][1] != 1:
                err(f'block {b["blk"].bid:#x}: in_ready low inside block at cycle {c}')
                break
    comp = [b for b in blocks if b['complete']]
    if cfg['latency']:
        for b in comp:
            if b['nxt'] == 16:
                if b['rowcyc'][0] - b['last'] > 64:
                    err(f'block {b["blk"].bid:#x}: first-row latency {b["rowcyc"][0] - b["last"]}')
                if b['rowcyc'][15] - b['last'] > 80:
                    err(f'block {b["blk"].bid:#x}: last-row latency {b["rowcyc"][15] - b["last"]}')
    if cfg['continuous'] and comp:
        for c in range(comp[0]['first'], comp[-1]['last'] + 1):
            if cyc[c][1] != 1 or cyc[c][0] != 1:
                err(f'continuous stream: in_valid/in_ready not high at cycle {c}')
                break
        for p, q in zip(comp, comp[1:]):
            if q['first'] - p['first'] != width(p['blk'].mode):
                err(f'block {q["blk"].bid:#x}: start interval {q["first"] - p["first"]}')
                break
    if cfg['steady'] and comp:
        k = cfg['steady']
        for c in range(comp[0]['first'] + 64, comp[-1]['last'] + 1):
            pop = bin(cyc[c][2]).count('1')
            if pop != k or cyc[c][1] != 1:
                err(f'steady window: cycle {c} has {pop} valid slots (need {k}), in_ready={cyc[c][1]}')
                break

    shown = [e for e in errs if e]
    for e in shown:
        print('ERROR', e)
    ok = not errs
    print(f'{"PASS" if ok else "FAIL"} {name} seed={seed} blocks={len(comp)} lanes_checked={nchk} '
          f'classes={stats} oracle_blocks={len(sample)} resets={len(resets)} errors={len(errs)}')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
