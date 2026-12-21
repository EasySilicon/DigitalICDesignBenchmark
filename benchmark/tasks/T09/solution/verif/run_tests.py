#!/usr/bin/env python3
"""T09 self-checking regression driver (candidate-written).

Builds verif/tb_cpu.sv + the RTL listed in rtl/files.f with Icarus Verilog,
runs directed, random-differential, ACT4-ELF, cycle-budget, bus-wait and
reset-injection tests, compares every retirement / trap / bus transaction
and the final memory with the reference model, and writes results.json.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import programs as P                       # noqa: E402
from rvasm import BASE, MEM_BYTES, TOHOST  # noqa: E402
from rvmodel import Model, ModelError      # noqa: E402

DEFAULT_SEED = 20260925


def derive(seed, *parts):
    text = repr((seed,) + parts).encode()
    return int.from_bytes(hashlib.sha256(text).digest()[:4], "little") & 0x7FFF_FFFF


# ----------------------------------------------------------------------
# images
# ----------------------------------------------------------------------
def load_elf(path):
    elf = Path(path).read_bytes()
    if elf[:4] != b"\x7fELF" or elf[4] != 1 or elf[5] != 1:
        raise ValueError("expected little-endian ELF32")
    entry, phoff = struct.unpack_from("<II", elf, 24)
    phentsize, phnum = struct.unpack_from("<HH", elf, 42)
    if entry != BASE:
        raise ValueError("unexpected ELF entry")
    image = bytearray(MEM_BYTES)
    for index in range(phnum):
        kind, offset, vaddr, _paddr, filesz, memsz, _flags, _align = struct.unpack_from(
            "<IIIIIIII", elf, phoff + index * phentsize)
        if kind != 1 or memsz == 0:
            continue
        if vaddr < BASE or vaddr + memsz > BASE + MEM_BYTES:
            raise ValueError("PT_LOAD outside the image")
        image[vaddr - BASE:vaddr - BASE + filesz] = elf[offset:offset + filesz]
    return image


def write_hex(image, path):
    words = struct.unpack("<%dI" % (MEM_BYTES // 4), bytes(image))
    out = []
    expect = -1
    for index, value in enumerate(words):
        if value == 0:
            continue
        if index != expect:
            out.append("@%x" % index)
        out.append("%08x" % value)
        expect = index + 1
    Path(path).write_text("\n".join(out) + "\n")


# ----------------------------------------------------------------------
# simulation and trace comparison
# ----------------------------------------------------------------------
class Sim:
    def __init__(self, vvp, workdir):
        self.vvp = str(vvp)
        self.workdir = Path(workdir)

    def run(self, tag, image, max_cycles, seed=1, resp=1, ready=0, reset_at=-1,
            reset_phase=0, ftrace=0):
        base = self.workdir / tag
        hexfile, trace, memout = (str(base) + ext for ext in (".hex", ".trace", ".mem"))
        write_hex(image, hexfile)
        cmd = ["vvp", "-N", self.vvp, f"+IMAGE={hexfile}", f"+TRACE={trace}",
               f"+MEMOUT={memout}", f"+MAX_CYCLES={max_cycles}", f"+SEED={seed}",
               f"+RESP={resp}", f"+READY={ready}", f"+RESET_AT={reset_at}",
               f"+RESET_PHASE={reset_phase}", f"+FTRACE={ftrace}"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        result = {"rc": proc.returncode, "stdout": proc.stdout[-2000:] + proc.stderr[-2000:],
                  "events": [], "bus": [], "rsp": [], "fetch": [], "errors": [],
                  "done": None, "reset_index": None, "reset_cycle": None, "mem": None}
        if not os.path.exists(trace):
            result["errors"].append("no trace produced: " + result["stdout"])
            return result
        with open(trace) as handle:
            for line in handle:
                f = line.split()
                if not f:
                    continue
                k = f[0]
                if k == "C":
                    result["events"].append(("C", int(f[2], 16), int(f[3], 16), int(f[4]),
                                             int(f[5], 16), int(f[6], 16), int(f[7], 16),
                                             int(f[8], 16), int(f[1])))
                elif k == "T":
                    result["events"].append(("T", int(f[2], 16), int(f[3]), int(f[4], 16),
                                             int(f[1])))
                elif k == "B":
                    result["bus"].append((int(f[2]), int(f[3], 16), int(f[4], 16),
                                          int(f[5], 16), int(f[6]), int(f[1])))
                elif k == "R":
                    result["rsp"].append((int(f[1]), int(f[2], 16), int(f[3])))
                elif k == "F":
                    result["fetch"].append((int(f[1]), int(f[2], 16)))
                elif k == "E":
                    result["errors"].append(line.strip())
                elif k == "X":
                    result["reset_index"] = (len(result["events"]), len(result["bus"]),
                                             len(result["rsp"]), len(result["fetch"]))
                    result["reset_cycle"] = int(f[1])
                elif k == "D":
                    result["done"] = (int(f[1]), int(f[2], 16), int(f[3]))
        if os.path.exists(memout):
            words = []
            with open(memout) as handle:
                for line in handle:
                    line = line.strip()
                    if line and not line.startswith("//") and not line.startswith("@"):
                        words.append(int(line, 16))
            result["mem"] = words
        for path in (hexfile, trace, memout):
            try:
                os.remove(path)
            except OSError:
                pass
        return result


def fmt_event(event):
    if event[0] == "C":
        return "C pc=%08x insn=%08x rd=%d wdata=%08x maddr=%08x strb=%x mdata=%08x" % event[1:8]
    return "T pc=%08x cause=%d tval=%08x" % event[1:4]


def compare(sim, model):
    """Return a list of mismatch descriptions (empty when everything agrees)."""
    errors = list(sim["errors"])
    if sim["rc"] != 0:
        errors.append(f"simulator exit code {sim['rc']}: {sim['stdout']}")
    if sim["done"] is None:
        errors.append("no completion record")
        return errors
    events, bus, rsp = sim["events"], sim["bus"], sim["rsp"]
    if sim["reset_index"] is not None:
        ne, nb, nr, _nf = sim["reset_index"]
        before = [e[:-1] for e in events[:ne]]
        if before != model.events[:len(before)]:
            errors.append("commits before the injected reset are not a prefix of the expected trace")
        events, bus, rsp = events[ne:], bus[nb:], rsp[nr:]
    got = [e[:-1] for e in events]
    exp = model.events
    for index in range(max(len(got), len(exp))):
        g = got[index] if index < len(got) else None
        e = exp[index] if index < len(exp) else None
        if g != e:
            lo = max(0, index - 20)
            context = "; ".join(fmt_event(x) for x in exp[lo:index + 3])
            errors.append("retirement %d differs: got %s expected %s | expected context: %s" % (
                index, fmt_event(g) if g else "nothing", fmt_event(e) if e else "nothing",
                context))
            break
    gbus = [b[:-1] for b in bus]
    if len(gbus) != len(model.bus):
        errors.append(f"bus transaction count {len(gbus)} != expected {len(model.bus)}")
    for index, (g, e) in enumerate(zip(gbus, model.bus)):
        mask = sum(0xFF << (8 * lane) for lane in range(4) if e[2] >> lane & 1)
        if (g[0], g[1], g[2], g[4]) != (e[0], e[1], e[2], e[4]) or (g[3] & mask) != (e[3] & mask):
            errors.append(f"bus transaction {index} differs: got {g} expected {e}")
            break
    if len(rsp) != len(bus):
        errors.append(f"{len(bus)} accepted requests but {len(rsp)} accepted responses")
    if sim["done"][1] != model.tohost:
        errors.append(f"tohost {sim['done'][1]:#x} != expected {model.tohost:#x}")
    if sim["mem"] is not None:
        exp_words = struct.unpack("<%dI" % (MEM_BYTES // 4), bytes(model.mem))
        if len(sim["mem"]) != len(exp_words):
            errors.append("memory dump has the wrong size")
        elif tuple(sim["mem"]) != exp_words:
            bad = next(i for i in range(len(exp_words)) if sim["mem"][i] != exp_words[i])
            errors.append("final memory differs at %08x: got %08x expected %08x" % (
                BASE + 4 * bad, sim["mem"][bad], exp_words[bad]))
    return errors


def run_model(image):
    model = Model(image)
    model.run()
    return model


def commit_cycles(sim):
    return [e[-1] for e in sim["events"] if e[0] == "C"]


# ----------------------------------------------------------------------
# test bodies: each returns (errors, info)
# ----------------------------------------------------------------------
def t_program(sim, tag, image, seed, resp, ready, min_retired=0, **kw):
    model = run_model(image)
    steps = model.retired + model.traps
    result = sim.run(tag, image, 100 * steps + 10000, seed=seed, resp=resp, ready=ready, **kw)
    errors = compare(result, model)
    if model.tohost != 1:
        errors.append(f"reference model ended with tohost={model.tohost}")
    if model.retired < min_retired:
        errors.append(f"program retires only {model.retired} instructions")
    info = {"retired": model.retired, "traps": model.traps, "bus": len(model.bus),
            "cycles": result["done"][0] if result["done"] else None,
            "image_sha256": hashlib.sha256(bytes(image)).hexdigest()[:16]}
    return errors, info, result, model


def t_latency(sim, tag, seed):
    asm = P.cyc_addi_stream()
    image = asm.image()
    errors, info, result, model = t_program(sim, tag, image, seed, 1, 0, ftrace=1)
    fetch = {}
    order = []
    for cycle, addr in result["fetch"]:
        if BASE <= addr < BASE + 256:
            if addr in fetch:
                errors.append(f"duplicate fetch of {addr:#x}")
            fetch[addr] = cycle
            order.append((cycle, addr))
    for index, (cycle, addr) in enumerate(order):
        if addr != BASE + 4 * index or (index and cycle != order[index - 1][0] + 1):
            errors.append(f"fetch {index} not consecutive: cycle {cycle} addr {addr:#x}")
            break
    commits = [e for e in result["events"] if e[0] == "C"][:64]
    for index, event in enumerate(commits):
        pc = BASE + 4 * index
        if event[1] != pc or pc not in fetch or event[-1] != fetch[pc] + 4:
            errors.append("PC %08x: fetch cycle %s commit cycle %d (expected fetch+4)" % (
                pc, fetch.get(pc), event[-1]))
            break
    if len(commits) != 64:
        errors.append("fewer than 64 commits")
    return errors, info


def cycle_metrics(sim, tag, kind, dep, seed, resp, ready):
    asm = P.cyc_program(kind, dep)
    image = asm.image()
    errors, info, result, model = t_program(sim, tag, image, seed, resp, ready)
    body, tail = asm.labels["body"], asm.labels["tail"]
    consumer_pc = body + 4 if kind == "load_branch" else tail - 4
    when = {e[1]: e[-1] for e in result["events"] if e[0] == "C"}
    cycles = commit_cycles(result)
    if not cycles or body not in when or consumer_pc not in when:
        errors.append("producer/consumer retirement not observed")
        return errors, None
    return errors, {"gap": when[consumer_pc] - when[body], "span": cycles[-1] - cycles[0] + 1,
                    "n": model.retired, "m": len(model.bus)}


def t_cycle_pair(sim, tag, kind, seed, resp, ready, is_load):
    errors = []
    e1, dep = cycle_metrics(sim, tag + "_d", kind, True, seed, resp, ready)
    e2, ind = cycle_metrics(sim, tag + "_i", kind, False, seed, resp, ready)
    errors += e1 + e2
    info = {"dependent": dep, "independent": ind}
    if dep is None or ind is None:
        return errors, info
    allow = 1 if is_load else 0
    if dep["gap"] - ind["gap"] > allow:
        errors.append(f"retirement gap grows by {dep['gap'] - ind['gap']} (limit {allow})")
    if dep["span"] - ind["span"] > allow:
        errors.append(f"retirement span grows by {dep['span'] - ind['span']} (limit {allow})")
    if kind != "load_branch":
        for label, m, h in (("dependent", dep, allow), ("independent", ind, 0)):
            budget = m["n"] + m["m"] * (resp + ready) + h
            m["budget"] = budget
            if m["span"] > budget:
                errors.append(f"{label} span {m['span']} exceeds budget {budget}")
    return errors, info


def t_reset(sim, tag, image, seed, resp, ready, reset_at, phase):
    errors, info, result, model = t_program(sim, tag, image, seed, resp, ready,
                                            reset_at=reset_at, reset_phase=phase, ftrace=1)
    if result["reset_index"] is None:
        errors.append("reset was not injected (program finished first)")
    else:
        nf = result["reset_index"][3]
        after = result["fetch"][nf:]
        if not after or after[0][1] != BASE:
            errors.append("first fetch after reset is not the reset PC")
        elif after[0][0] != result["reset_cycle"] + (0 if phase == 2 else 2):
            errors.append("first fetch after reset is not on the first clock edge after release")
        info["reset_cycle"] = result["reset_cycle"]
    return errors, info


def t_act(sim, tag, elf, seed, sail_steps):
    image = load_elf(elf)
    errors, info, result, model = t_program(sim, tag, image, seed, 0, -1)
    info["elf_sha256"] = hashlib.sha256(Path(elf).read_bytes()).hexdigest()
    info["model_steps"] = model.retired + model.traps
    info["sail_steps"] = sail_steps
    return errors, info


def t_public(seed):
    env = dict(os.environ, OBJCACHE="")
    proc = subprocess.run([sys.executable, str(ROOT / "evaluator" / "public_check.py"), "T09",
                           str(ROOT), "--seed", str(seed)], capture_output=True, text=True,
                          env=env, timeout=600)
    errors = [] if proc.returncode == 0 else ["public smoke failed: " + proc.stdout[-1500:]]
    return errors, {}


# ----------------------------------------------------------------------
def build_tests(sim, seed, quick=False):
    tests = []        # (name, seed, callable)

    def add(name, tseed, fn):
        tests.append((name, tseed, fn))

    def tag(name, tseed):
        return hashlib.sha1(f"{name}:{tseed}".encode()).hexdigest()[:16]

    # Directed templates: two value variants each, one with fixed minimum bus
    # timing and one with random ready/response waits.
    variants = 1 if quick else 2
    for group, templates in P.DIRECTED.items():
        for template in templates:
            for variant in range(variants):
                tseed = derive(seed, group, template.__name__, variant)
                name = f"{group}/{template.__name__}/v{variant}"

                def fn(template=template, tseed=tseed, variant=variant, name=name):
                    image = template(random.Random(tseed)).image()
                    resp, ready = (1, 0) if variant == 0 else (0, -1)
                    return t_program(sim, tag(name, tseed), image, tseed, resp, ready)[:2]
                add(name, tseed, fn)

    # Random differential programs
    per_mode = 4 if quick else 34
    for mode in ("INT", "MEM", "TRAP"):
        for index in range(per_mode):
            tseed = derive(seed, "diff", mode, index)
            name = f"CPU-DIFF-{mode}/prog{index:02d}"

            def fn(mode=mode, tseed=tseed, index=index, name=name):
                image = P.random_program(tseed, mode).image()
                resp, ready = ((1, 0), (0, -1), (0, -1))[index % 3]
                return t_program(sim, tag(name, tseed), image, tseed, resp, ready,
                                 min_retired=1000)[:2]
            add(name, tseed, fn)

    # Locked ACT4 ELFs shipped with the public material (self-checking programs)
    act_dir = ROOT / "evaluator" / "act4_elfs"
    sail = {}
    if (act_dir / "SAIL_RESULTS.json").is_file():
        for entry in json.loads((act_dir / "SAIL_RESULTS.json").read_text())["results"]:
            sail[entry["path"]] = entry["steps"]
    elfs = sorted(act_dir.glob("rv32i/*/*.elf")) if act_dir.is_dir() else []
    if quick:
        elfs = elfs[:6]
    for elf in elfs:
        rel = str(elf.relative_to(act_dir))
        tseed = derive(seed, "act", rel)
        name = f"CPU-ACT/{elf.stem}"
        add(name, tseed, lambda elf=elf, tseed=tseed, name=name, rel=rel:
            t_act(sim, tag(name, tseed), elf, tseed, sail.get(rel)))

    # Cycle budget group (22 checks): n+4 latency, 6 ALU pairs, 5 load pairs x 3 bus timings
    add("CPU-PIPE-CYCLES/addi_stream_latency", seed,
        lambda: t_latency(sim, tag("lat", seed), seed))
    for kind in P.CYC_ALU:
        name = f"CPU-PIPE-CYCLES/alu_{kind}"
        add(name, seed, lambda kind=kind, name=name:
            t_cycle_pair(sim, tag(name, seed), kind, seed, 1, 0, False))
    for kind in P.CYC_LOAD:
        for resp, ready in ((1, 0), (8, 0), (1, 3)):
            name = f"CPU-PIPE-CYCLES/{kind}_r{resp}_d{ready}"
            add(name, seed, lambda kind=kind, name=name, resp=resp, ready=ready:
                t_cycle_pair(sim, tag(name, seed), kind, seed, resp, ready, True))

    # Bus waits: fixed (response, ready) grid and random-wait seeds on memory-heavy programs
    grid = [(r, d) for r in (1, 2, 3, 5, 8) for d in (0, 1, 3)]
    if quick:
        grid = grid[:3]
    for resp, ready in grid:
        tseed = derive(seed, "pipe-mem-grid", resp, ready)
        name = f"CPU-PIPE-MEM/grid_r{resp}_d{ready}"

        def fn(tseed=tseed, name=name, resp=resp, ready=ready):
            image = P.random_program(tseed, "MEM", units=300).image()
            return t_program(sim, tag(name, tseed), image, tseed, resp, ready)[:2]
        add(name, tseed, fn)
    for index in range(4 if quick else 24):
        tseed = derive(seed, "pipe-mem-rand", index)
        name = f"CPU-PIPE-MEM/random_wait{index:02d}"

        def fn(tseed=tseed, name=name, index=index):
            mode = "TRAP" if index % 2 else "MEM"
            image = P.random_program(tseed, mode, units=400).image()
            return t_program(sim, tag(name, tseed), image, tseed, 0, -1)[:2]
        add(name, tseed, fn)

    # Flush: wrong-path store markers under every bus timing
    for index, template in enumerate((P.trap_wrong_path_branch, P.trap_wrong_path_jal,
                                      P.trap_wrong_path_jalr, P.trap_branch_load_use,
                                      P.trap_no_younger_store, P.trap_mret)):
        for resp, ready in ((2, 0), (8, 2), (0, -1)):
            tseed = derive(seed, "flush", index, resp, ready)
            name = f"CPU-PIPE-FLUSH/{template.__name__}_r{resp}_d{ready}"

            def fn(template=template, tseed=tseed, name=name, resp=resp, ready=ready):
                image = template(random.Random(tseed)).image()
                return t_program(sim, tag(name, tseed), image, tseed, resp, ready)[:2]
            add(name, tseed, fn)

    # Reset injection: idle/early, ALU stream, load waits, near branches
    reset_cases = [
        ("idle", lambda r: P.cyc_addi_stream().image(), 1, 0, [3, 4, 5, 6]),
        ("alu_stream", lambda r: P.cyc_addi_stream().image(), 1, 0, [9, 20, 37]),
        ("load_wait", lambda r: P.mem_copy_loop(r).image(), 8, 0, [16, 18, 21, 25, 29, 40]),
        ("load_ready_wait", lambda r: P.mem_copy_loop(r).image(), 1, 3, [17, 19, 22, 31]),
        ("near_branch", lambda r: P.int_branches(r).image(), 1, 0, [14, 15, 16, 17, 18, 33]),
        ("trap_flow", lambda r: P.trap_back_to_back(r).image(), 0, -1, [18, 24, 30, 41]),
    ]
    for label, make, resp, ready, points in reset_cases:
        if quick:
            points = points[:1]
        for point in points:
            for phase in (0, 1, 2):
                tseed = derive(seed, "reset", label, point, phase)
                name = f"CPU-PIPE-RESET/{label}_c{point}_p{phase}"

                def fn(make=make, tseed=tseed, name=name, resp=resp, ready=ready, point=point,
                       phase=phase):
                    image = make(random.Random(tseed))
                    return t_reset(sim, tag(name, tseed), image, tseed, resp, ready, point, phase)
                add(name, tseed, fn)

    if (ROOT / "evaluator" / "public_check.py").is_file() and shutil.which("verilator"):
        add("PUBLIC-SMOKE/verilator_tb_T09", seed, lambda: t_public(seed))
    return tests


def tool_version(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        text = (out.stdout or out.stderr).strip().splitlines()
        return text[0] if text else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "not available"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=int(os.environ.get("BENCH_SEED", DEFAULT_SEED)))
    parser.add_argument("--jobs", type=int, default=min(16, os.cpu_count() or 4))
    parser.add_argument("--quick", action="store_true", help="reduced developer subset")
    parser.add_argument("--only", default="", help="substring filter on test names")
    parser.add_argument("--output", type=Path, default=ROOT / "results.json")
    parser.add_argument("--rtl-dir", type=Path, default=ROOT / "rtl",
                        help="alternative RTL directory (used for mutation sanity runs)")
    args = parser.parse_args()
    started = time.monotonic()

    workdir = Path(tempfile.mkdtemp(prefix="t09_verif_"))
    tests_out = []
    ok = True
    try:
        sources = [str(args.rtl_dir / line.strip())
                   for line in (args.rtl_dir / "files.f").read_text().splitlines()
                   if line.strip() and not line.strip().startswith(("#", "//"))]
        vvp = workdir / "tb_cpu.vvp"
        build = subprocess.run(["iverilog", "-g2012", "-Wall", "-s", "tb_cpu", "-o", str(vvp),
                                str(HERE / "tb_cpu.sv")] + sources, capture_output=True, text=True)
        if build.returncode != 0:
            print(build.stdout + build.stderr)
            tests_out.append({"name": "BUILD/iverilog", "seed": args.seed, "passed": False,
                              "detail": (build.stdout + build.stderr)[-4000:]})
            ok = False
        else:
            tests_out.append({"name": "BUILD/iverilog", "seed": args.seed, "passed": True})
            sim = Sim(vvp, workdir)
            tests = [t for t in build_tests(sim, args.seed, args.quick) if args.only in t[0]]
            if args.rtl_dir.resolve() != (ROOT / "rtl").resolve():
                tests = [t for t in tests if not t[0].startswith("PUBLIC-SMOKE")]

            def execute(test):
                name, tseed, fn = test
                begin = time.monotonic()
                try:
                    errors, info = fn()
                except (ModelError, ValueError, KeyError, IndexError, OSError,
                        subprocess.TimeoutExpired) as exc:
                    errors, info = [f"{type(exc).__name__}: {exc}"], {}
                entry = {"name": name, "seed": int(tseed), "passed": not errors,
                         "elapsed_seconds": round(time.monotonic() - begin, 3)}
                if info:
                    entry["info"] = info
                if errors:
                    entry["errors"] = [e[:3000] for e in errors[:6]]
                return entry

            with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
                for entry in pool.map(execute, tests):
                    tests_out.append(entry)
                    if not entry["passed"]:
                        ok = False
                        print(f"FAIL {entry['name']} seed={entry['seed']}")
                        for err in entry["errors"]:
                            print("     " + err[:1200])
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    groups = {}
    for entry in tests_out:
        group = entry["name"].split("/")[0]
        total, passed = groups.get(group, (0, 0))
        groups[group] = (total + 1, passed + int(entry["passed"]))
    summary = {g: {"total": t, "passed": p} for g, (t, p) in sorted(groups.items())}
    results = {
        "task": "T09",
        "bench_seed": args.seed,
        "passed": ok,
        "summary": summary,
        "tests": tests_out,
        "tool_versions": {
            "iverilog": tool_version(["iverilog", "-V"]),
            "vvp": tool_version(["vvp", "-V"]),
            "verilator": tool_version(["verilator", "--version"]),
            "python": sys.version.split()[0],
        },
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    args.output.write_text(json.dumps(results, indent=2) + "\n")
    for group, counts in summary.items():
        print(f"{group:18s} {counts['passed']}/{counts['total']}")
    total = len(tests_out)
    passed = sum(1 for e in tests_out if e["passed"])
    print(f"T09 self-check: {passed}/{total} passed, seed={args.seed}, "
          f"{results['elapsed_seconds']} s -> {args.output}")
    return 0 if ok and total > 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
