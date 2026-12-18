"""Audit both public boundaries and optionally replay all ten reference submissions."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import workspace as ws

ROOT = ws.ROOT
REPO = ROOT.parents[1]
if not __debug__:
    raise RuntimeError("Run checks without -O")


def audit(out):
    sys.path.insert(0, str(REPO / "benchmark"))
    from prepare_trial import copy_public_task_materials
    count = 0
    for pilot, key in ws.PILOTS.items():
        task = ROOT / "tasks" / key
        public = out / "solver" / key
        ws.export(key, public)
        allowed = ws.inspect_task(key)
        assert {p.relative_to(public).as_posix(): p.read_bytes()
                for p in public.rglob("*") if p.is_file()} == allowed
        trusted = task / "tests/trusted"
        assert allowed["public/interface.sv"] == (trusted / "interface_ref.sv").read_bytes()
        ref = json.loads((trusted / "ppa/reference.json").read_text())
        assert ref["task"] == key and ref["total"] == 72
        assert ref["formal"]["safety"] == ref["formal"]["cover"] == "pass"
        assert ref["functional"]["all_passed"]
        assert ref["source"] == {p.name: ws.hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in (task / "solution/rtl").iterdir()}
        for name, digest in ref["profile"]["tests"].items():
            assert ws.hashlib.sha256((trusted / name).read_bytes()).hexdigest() == digest
        assert allowed["public/interface.json"] == (trusted / "interface_ref.json").read_bytes()
        assert json.loads(allowed["public/interface.json"])["top_module"] == key.replace("-", "_")
        for path in trusted.rglob("*.py"):
            if path.name not in {"vectors.py", "dma.py", "oracle.py"}:
                canonical = ROOT / "tasks/dma-2d/tests/trusted" / path.relative_to(trusted)
                assert path.read_bytes() == canonical.read_bytes(), path
        direct = out / "pilot" / pilot
        direct.mkdir(parents=True)
        copy_public_task_materials(pilot, direct)
        files = {p.relative_to(direct).as_posix() for p in direct.rglob("*") if p.is_file()}
        expected = {"README.md", "README.en.md", "acceptance.md", "task.md", "task.yaml", "public/tb.sv"}
        assert files == {"benchmark/README.md"} | {f"benchmark/tasks/{pilot}/{f}" for f in expected}
        count += len(allowed)
    print(f"10 public workspaces per format, {count} Harbor inputs verified", flush=True)


def contamination(out):
    # Exercise the exporter on disposable copies only.
    try:
        for mode in ("extra", "link", "modified"):
            ws.ROOT = out / mode / "evaluator/harbor"
            env = ws.ROOT / "tasks/dma-2d/environment"
            shutil.copytree(ROOT / "tasks/dma-2d", env.parent)
            shutil.copy2(ROOT / "public-sha256.json", ws.ROOT)
            source = env.parent / "solution/rtl/dma_2d.sv"
            if mode == "extra":
                shutil.copy2(source, env / "rtl/dma_2d.sv")
            elif mode == "link":
                target = env / "spec/intent.md"
                target.unlink()
                target.symlink_to(source)
            else:
                shutil.copy2(source, env / "spec/intent.md")
            dst = out / f"denied-{mode}"
            try:
                ws.export("T11", dst)
            except ValueError:
                assert not dst.exists()
            else:
                raise AssertionError(mode)
    finally:
        ws.ROOT = ROOT
    print("Rejected extra RTL, linked input and overwritten spec", flush=True)


def replay(key, out):
    task = ROOT / "tasks" / key
    # Keep this separate from the audited solver workspace.
    work = out / "oracle" / key
    ws.export(key, work)
    reward = work.parent / (key + ".reward")
    env = dict(os.environ, WORK=str(work), REWARD=str(reward), SKY_RUNS=str(out / "runs"),
               VERIFIER_LOGS_DIR=str(out / "logs" / key))
    subprocess.run([task / "solution/solve.sh"], env=env, check=True)
    result = subprocess.run([task / "tests/test.sh"], env=env, stdout=subprocess.PIPE,
                            text=True, check=True)
    receipt = Path(result.stdout.splitlines()[0]) / "grade.json"
    grade = json.loads(receipt.read_text())
    ref = json.loads((task / "tests/trusted/ppa/reference.json").read_text())
    for field in ("profile", "source", "functional", "metrics", "formal", "total"):
        assert grade[field] == ref[field], (key, field, receipt)
    assert abs(float(reward.read_text()) - 0.72) < 1e-9
    print(key, grade["functional"]["passed_scenarios"], "PASS", receipt, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    if args.out.resolve().is_relative_to(REPO):
        parser.error("use a directory outside this checkout")
    args.out.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="audit-", dir=args.out.resolve()))
    print(out, flush=True)
    audit(out)
    contamination(out)
    if args.replay:
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            list(pool.map(lambda key: replay(key, out), ws.TASKS))
