from common import *

def snapshot(source, dest):
    dest.mkdir()
    root = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        count = 0
        for directory, folders, files, fd in os.fwalk(".", dir_fd=root, follow_symlinks=False):
            count += len(folders) + len(files)
            if count > 128:
                raise SubmissionError("too many RTL entries")
            for name in folders + files:
                relative = Path(directory) / name
                if not valid_relative(relative.as_posix()):
                    raise SubmissionError(f"invalid submission path {relative}")
                mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                if name in folders and stat.S_ISDIR(mode):
                    continue
                if not stat.S_ISREG(mode) or (
                    relative != Path("filelist.f") and relative.suffix not in (".v", ".sv", ".vh", ".svh")
                ):
                    raise SubmissionError(f"invalid submission artifact {relative}")
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as src:
                    if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                        raise SubmissionError(f"invalid submission artifact {relative}")
                    contents = src.read(1024 * 1024 + 1)
                if len(contents) > 1024 * 1024:
                    raise SubmissionError(f"oversized RTL artifact {relative}")
                target = dest / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(contents)
    finally:
        os.close(root)
    listing = dest / "filelist.f"
    entries = [line.strip() for line in listing.read_text().splitlines() if line.strip()]
    if not entries or len(entries) != len(set(entries)) or not all(
        valid_relative(entry) and Path(entry).suffix in (".v", ".sv") and (dest / entry).is_file()
        for entry in entries
    ):
        raise SubmissionError("invalid RTL filelist")
    listing.write_text("".join(f"{entry}\n" for entry in entries))
    for path in dest.rglob("*"):
        if path.is_file() and path != listing:
            validate_sv(path, dest)
    return entries


def signature(path, top):
    tree = json.loads(path.read_text())
    module = next((m for m in tree["modulesp"] if m["type"] == "MODULE" and m["origName"] == top), None)
    if module is None:
        raise SubmissionError(f"missing top-level module {top}")
    types = {node["addr"]: node for part in tree["miscsp"]
             if part["type"] == "TYPETABLE" for node in part["typesp"]}
    return {var["origName"]: (var["direction"], types[var["dtypep"]].get("range"))
            for var in module["stmtsp"] if var.get("isPrimaryIO") and var.get("direction")}
