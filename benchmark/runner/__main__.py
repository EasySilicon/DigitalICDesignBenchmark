"""Initialize a workspace or run a benchmark suite from a local YAML file."""

from __future__ import annotations

import argparse
from pathlib import Path
import shlex
import sys

from .config import ADAPTERS, load_config
from .orchestrator import SuiteRunner
from .workspace import initialize_workspace


def main() -> int:
    init = sys.argv[1:2] == ["init"]
    parser = argparse.ArgumentParser(
        prog="python3 -m benchmark.runner" + (" init" if init else ""),
        description=__doc__, epilog=None if init else "Create a configuration with: python3 -m benchmark.runner init ../dicd-work")
    if init:
        parser.add_argument("directory", type=Path)
        parser.add_argument("--name", default="runner", help="configuration and trial name")
        parser.add_argument("--adapter", choices=sorted(ADAPTERS - {"fake"}))
        parser.add_argument("--orfs-root", type=Path, help="OpenROAD-flow-scripts checkout")
        parser.add_argument("--keep-private", action="store_true", help="retain private CLI files after submission")
        args = parser.parse_args(sys.argv[2:])
        try:
            path = initialize_workspace(**vars(args))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(f"Review agent, orfs_root and tool mounts in {path}")
        print(f"python3 -m benchmark.runner {shlex.quote(str(path))} --preflight-only")
        return 0

    parser.add_argument("config", type=Path)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()
    try:
        runner = SuiteRunner(load_config(args.config))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    runner.main(preflight_only=args.preflight_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
