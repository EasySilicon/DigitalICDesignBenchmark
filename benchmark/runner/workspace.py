"""Create named runner configurations without launching a CLI or reading its profile."""

from __future__ import annotations

import os
from pathlib import Path
import re

import yaml

from .adapters import configure_local_cli

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).with_name("runner.example.yaml")


def find_orfs(explicit: Path | None) -> Path | None:
    if explicit or os.environ.get("ORFS_ROOT"):
        root = (explicit or Path(os.environ["ORFS_ROOT"])).expanduser().resolve()
        if not (root / "flow/Makefile").is_file():
            raise ValueError(f"missing ORFS flow/Makefile under {root}")
        return root
    candidates = [REPO.parent / "OpenROAD-flow-scripts", Path("/opt/OpenROAD-flow-scripts")]
    if os.environ.get("FLOW_HOME"):
        candidates.insert(0, Path(os.environ["FLOW_HOME"]).expanduser().resolve().parent)
    return next((p for p in candidates if (p / "flow/Makefile").is_file()), None)


def initialize_workspace(directory: Path, *, name: str = "runner", adapter: str | None = None,
                         orfs_root: Path | None = None, keep_private: bool = False) -> Path:
    root = directory.expanduser().resolve()
    if root.is_relative_to(REPO) or REPO.is_relative_to(root):
        raise ValueError("workspace and source repository must not overlap")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise ValueError("use a simple trial name, e.g. run-01")
    path = root / "config" / f"{name}.yaml"
    folders = [root / part for part in ("config", "trials", "locks")]
    if keep_private:
        folders.append(root / "private")
    for folder in folders:
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise ValueError(f"expected a directory inside the workspace: {folder}")
    for entry in (path, root / "trials" / name):
        if entry.exists() or entry.is_symlink():
            raise ValueError(f"{entry} already exists. Use the existing configuration or choose another --name")

    data = yaml.safe_load(TEMPLATE.read_text())
    orfs = find_orfs(orfs_root)
    data.update(repo_root=str(REPO), trial_root=f"../trials/{name}", orfs_root=str(orfs) if orfs else None)
    if keep_private:
        if (root / "private" / name).exists() or (root / "private" / name).is_symlink():
            raise ValueError(f"private state already exists for {name}. Choose another --name")
        data["private_root"] = "../private"
    configure_local_cli(data["agent"], adapter or data["agent"]["adapter"])
    # An optional tool suite must never turn into an automatic mount of a PATH parent.
    suite = Path(os.environ.get("OSS_CAD_SUITE", "/opt/oss-cad-suite")).expanduser().resolve()
    mounts = data["readonly_mounts"]
    if suite != Path("/usr") and (suite / "bin/yosys").is_file():
        if Path.home().is_relative_to(suite) or any(
                suite.is_relative_to(p) or p.is_relative_to(suite) for p in (root, REPO)):
            raise ValueError("OSS_CAD_SUITE must be separate from the repository and workspace")
        mounts.append({"source": str(suite), "target": "/opt/oss-cad-suite"})
    elif "OSS_CAD_SUITE" in os.environ:
        raise ValueError("OSS_CAD_SUITE must contain bin/yosys")

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for folder in folders:
        folder.mkdir(mode=0o700, exist_ok=True)
    with open(path, "x", opener=lambda f, flags: os.open(f, flags, 0o600)) as stream:
        yaml.safe_dump(data, stream, sort_keys=False)
    return path
