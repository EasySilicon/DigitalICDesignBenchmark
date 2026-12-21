"""Export a single solver workspace from reviewed, pinned public inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parent
PILOTS = {'T11': 'dma-2d', 'T12': 'burst-width-bridge', 'T13': 'multicast-switch', 'T14': 'ecc-scrub-store', 'T15': 'lz-stream-decoder', 'T16': 'sparse-mac', 'T17': 'rate-fir', 'T18': 'canonical-decoder', 'T19': 'packet-reassembly', 'T20': 'transactional-store'}
TASKS = tuple(PILOTS.values())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inspect_task(key):
    require(key in TASKS, "unknown task")
    task = ROOT.parents[1] / "tasks" / key
    env = task / "environment"
    metadata = tomllib.loads((task / "task.toml").read_text())
    require(metadata["metadata"]["task_id"] == key, "wrong ID")
    require(metadata["artifacts"] == ["/work/rtl"], "unsafe artifact scope")
    require(metadata["verifier"]["environment_mode"] == "separate", "shared grading")
    for section in (metadata, metadata["verifier"]):
        require(section["environment"]["network_mode"] == "no-network", "network access")
    spec = ("intent", "functions", "timing", "constraints")
    allowed = {"ndf.yaml", "ndf.lock", "public/interface.json", "public/interface.sv",
               "rtl/filelist.f", *(f"spec/{s}.md" for s in spec)}
    require(not any(p.is_symlink() for p in (task.parent, task, env)), "linked task")
    for path in env.rglob("*"):
        name = path.relative_to(env).as_posix()
        require(not path.is_symlink(), f"linked input {name}")
        require(name in ({"public", "rtl", "spec"} if path.is_dir() else allowed),
                f"unapproved entry {name}")
    result = {}
    for name in sorted(allowed | {"instruction.md"}):
        src = (task if name == "instruction.md" else env) / name
        require(src.is_file() and not src.is_symlink() and src.stat().st_nlink == 1,
                f"unsafe input {name}")
        content = src.read_bytes()
        require(not re.search(rb'(?i)/data/|/home/|solution/|tests/|reference\.json|\$fatal|always_ff|always_comb', content),
                f"unexpected private content {name}")
        result[name] = content
    top = metadata["metadata"]["top_module"]
    require(result["rtl/filelist.f"].split() == [(top + ".sv").encode()], "invalid starter")
    stub = re.sub(rb"//[^\n]*", b"", result["public/interface.sv"])
    require(re.fullmatch(rb"\s*module\s+" + re.escape(top.encode()) +
                         rb"\s*\([^;()]+\)\s*;\s*endmodule\s*", stub), "nonempty stub")
    return result


def export(key, destination):
    key = PILOTS.get(key, key)
    files = inspect_task(key)
    pins = json.loads((ROOT / "public-sha256.json").read_text())[key]
    require({k: hashlib.sha256(v).hexdigest() for k, v in files.items()} == pins,
            f"{key} public files changed since review")
    require(not destination.resolve().is_relative_to(ROOT.parents[1]), "use a path outside the repo")
    destination.mkdir(parents=True, exist_ok=False)
    for name, content in files.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=(*PILOTS, *TASKS))
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    export(args.task, args.destination)
