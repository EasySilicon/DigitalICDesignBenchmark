#!/usr/bin/env python3
"""Build the Verilator bench, run every test stream, check the logs with the
independent scoreboard and write results.json (delivery contract format)."""
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import tests as T


def tool_version(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip().splitlines()[0]
    except Exception as exc:                       # noqa: BLE001
        return f'unavailable ({exc})'


def main():
    t0 = time.monotonic()
    seed = int(os.environ.get('BENCH_SEED', '1'))
    build = os.path.join(ROOT, 'build', f'run_{seed}')
    shutil.rmtree(build, ignore_errors=True)
    os.makedirs(build)
    env = dict(os.environ)
    if not shutil.which('ccache'):
        env['OBJCACHE'] = ''       # this Verilator defaults to ccache; fall back to plain g++
    rtl = [os.path.join(ROOT, 'rtl', l.strip()) for l in open(os.path.join(ROOT, 'rtl', 'files.f'))
           if l.strip() and not l.startswith('#')]
    results = []
    cmd = ['verilator', '--binary', '--timing', '-Wno-fatal', '-j', str(min(16, os.cpu_count() or 4)),
           '--top-module', 'tb_mm', '--Mdir', os.path.join(build, 'obj'), *rtl,
           os.path.join(HERE, 'tb_mm.sv')]
    tc = time.monotonic()
    comp = subprocess.run(cmd, capture_output=True, text=True, env=env)
    open(os.path.join(build, 'compile.log'), 'w').write(comp.stdout + comp.stderr)
    binary = os.path.join(build, 'obj', 'Vtb_mm')
    compiled = comp.returncode == 0 and os.path.exists(binary)
    results.append(dict(name='verilator_build', seed=seed, passed=compiled,
                        elapsed_seconds=round(time.monotonic() - tc, 3)))
    if not compiled:
        print(comp.stdout[-3000:], comp.stderr[-3000:])

    def run_test(name):
        ts = time.monotonic()
        stim = os.path.join(build, f'{name}.stim')
        log = os.path.join(build, f'{name}.log')
        recs, _ = T.build(name, seed)
        T.write_stim(recs, stim, seed)
        sim = subprocess.run([binary, f'+stim={stim}', f'+log={log}'], capture_output=True, text=True)
        chk = subprocess.run([sys.executable, os.path.join(HERE, 'check_log.py'), name, str(seed), log,
                              '--oracle', '24'], capture_output=True, text=True)
        ok = sim.returncode == 0 and 'TB_DONE' in sim.stdout and chk.returncode == 0
        detail = (chk.stdout.strip().splitlines() or ['no checker output'])[-1]
        if not ok:
            detail = (sim.stdout[-500:] + chk.stdout[-1500:] + chk.stderr[-500:])
        return dict(name=name, seed=seed, passed=ok, elapsed_seconds=round(time.monotonic() - ts, 3),
                    detail=detail)

    if compiled:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for r in ex.map(run_test, T.ALL_TESTS):
                print(('PASS ' if r['passed'] else 'FAIL ') + r['name'], '|', r['detail'], flush=True)
                results.append(r)
    passed = all(r['passed'] for r in results) and compiled
    out = dict(task='T10', seed=seed, passed=passed, tests=results,
               tool_versions=dict(verilator=tool_version(['verilator', '--version']),
                                  python=sys.version.split()[0]),
               elapsed_seconds=round(time.monotonic() - t0, 3))
    json.dump(out, open(os.path.join(ROOT, 'results.json'), 'w'), indent=2)
    print(f'{"ALL PASS" if passed else "FAILED"}: {sum(r["passed"] for r in results)}/{len(results)} '
          f'tests, seed {seed}, {out["elapsed_seconds"]} s')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
