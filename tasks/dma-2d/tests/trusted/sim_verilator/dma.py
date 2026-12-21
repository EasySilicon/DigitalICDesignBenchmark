from common import *
SIM=Path(__file__).resolve().parent
sys.path.insert(0,str(SIM))
from vectors import generate
SCENARIO_COUNT=52
def snapshot_rtl(source, dest):
    limit = 1024 * 1024
    opened = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        dest.mkdir()
        count = 0
        for root, directories, files, fd in os.fwalk(".", follow_symlinks=False, dir_fd=opened):
            count += len(directories) + len(files)
            if count > 128:
                raise SubmissionError("too many source files")
            for name in directories + files:
                entry = Path(root) / name
                if not re.fullmatch(r"[A-Za-z0-9_./-]+", entry.as_posix()):
                    raise SubmissionError(f"unexpected RTL path {entry}")
                mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode) and name in directories:
                    continue
                if (not stat.S_ISREG(mode) or
                        (entry.suffix not in (".sv", ".svh", ".v", ".vh") and entry != Path("filelist.f"))):
                    raise SubmissionError(f"unexpected RTL artifact {entry}")
                handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(handle, "rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise SubmissionError(f"unexpected RTL artifact {entry}")
                    contents = stream.read(limit + 1)
                if len(contents) > limit:
                    raise SubmissionError(f"oversized RTL artifact {entry}")
                target = dest / entry
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(contents)
    finally:
        os.close(opened)
    filelist = dest / "filelist.f"
    if not filelist.is_file():
        raise SubmissionError("missing filelist.f")
    entries = [line.strip() for line in filelist.read_text().splitlines() if line.strip()]
    if not all(map(valid_relative, entries)):
        raise SubmissionError("invalid path in filelist")
    listed = [PurePosixPath(entry).as_posix() for entry in entries]
    filelist.write_text("".join(f"{entry}\n" for entry in listed))
    if not listed or len(set(listed)) != len(listed):
        raise SubmissionError("filelist must list unique design sources")
    for entry in listed:
        if not valid_relative(entry) or not (dest / entry).is_file() or Path(entry).suffix not in (".sv", ".v"):
            raise SubmissionError(f"invalid filelist source {entry}")
    if "dma_2d.sv" not in listed:
        raise SubmissionError("filelist must include dma_2d.sv")
    for file in dest.rglob("*"):
        if file.is_file() and file != filelist:
            validate_sv(file, dest)
    return listed


def port_signature(path):
    tree = json.loads(path.read_text())
    top = next(module for module in tree["modulesp"]
               if module["type"] == "MODULE" and module["origName"] == "dma_2d")
    types = {node["addr"]: node for part in tree["miscsp"]
             if part["type"] == "TYPETABLE" for node in part["typesp"]}
    return {var["origName"]: (var["direction"], types[var["dtypep"]].get("range", ""))
            for var in top["stmtsp"] if var.get("isPrimaryIO") and var.get("direction")}


def verify_interface(rtl_mounts, listed, build, log, contract):
    mounts = [*rtl_mounts, "--ro-bind", str(contract), "/public/interface.sv"]
    for name, inputs in (("contract", ["/public/interface.sv"]),
                         ("candidate", [f"/rtl/{entry}" for entry in listed])):
        isolated(
            mounts, "/build",
            ["/eda-tool/bin/verilator", "--json-only", "--json-only-output", f"/build/{name}.json",
             "--Mdir", "/build", "--top-module", "dma_2d", "-I/rtl", "-Wno-fatal", *inputs],
            env={"VERILATOR_ROOT": "/eda-tool/share/verilator"}, log=log,
        )
    try:
        expected = port_signature(build / "contract.json")
        actual = port_signature(build / "candidate.json")
    except (KeyError, StopIteration) as error:
        raise SubmissionError("unable to resolve the exact public module interface") from error
    if not expected or actual != expected:
        raise SubmissionError("candidate top ports differ from the public contract")


def simulate(source, run, *, selected=None, seed=621, contract=None, generate_vectors=generate,
             scenario_count=SCENARIO_COUNT, reverse_bytes=False, sim_flags=(), all_cases=False):
    contract = contract or SIM.parent / "interface_ref.sv"
    snapshot = run / "rtl"
    listed = snapshot_rtl(source, snapshot)
    vectors = run / "vectors.txt"
    with vectors.open("w") as file:
        for value in (seed,) if selected else (seed, seed + 7129):
            generate_vectors(value, file, selected=selected)
    with tempfile.TemporaryDirectory(prefix="build-", dir=run) as scratch:
        build = Path(scratch)
        rtl_mounts = ["--ro-bind", str(VERILATOR_VERSION), "/eda-tool",
                      "--ro-bind", str(snapshot), "/rtl",
                      "--bind", str(build), "/build"]
        with (run / "compile.log").open("w") as log:
            verify_interface(rtl_mounts, listed, build, log, contract)
            isolated(
                [*rtl_mounts, "--ro-bind", str(SIM / "check.cpp"), "/check.cpp"],
                "/build", ["/eda-tool/bin/verilator", "--cc", "--exe", "--build", "-j", "3",
                           "--Mdir", "/build", "--top-module", "dma_2d", "-I/rtl", "-Wno-fatal",
                           "-CFLAGS", "-std=c++17", *(f"/rtl/{name}" for name in listed), "/check.cpp"],
                env={"VERILATOR_ROOT": "/eda-tool/share/verilator"}, log=log, timeout=300,
            )
        simlog = run / "simulation.log"
        with simlog.open("w") as log:
            isolated(
                ["--ro-bind", str(build / "Vdma_2d"), "/simulation",
                 "--ro-bind", str(vectors), "/vectors.txt"],
                "/", ["/simulation", "/vectors.txt", *(["--reverse-bytes"] if reverse_bytes else []),
                      *sim_flags, *(["--all-cases"] if all_cases else [])], log=log,
            )
    expected_cases = 1 if selected else scenario_count
    log = simlog.read_text()
    if all_cases:
        result = re.findall(r"^RESULT_DMA (\d+) (\d+)$", log, re.M)
        if len(result) != 1 or int(result[0][1]) != expected_cases:
            raise SubmissionError("missing or incomplete trusted simulation result")
        count = int(result[0][0])
        if not 0 <= count <= expected_cases:
            raise SubmissionError("invalid trusted scenario count")
        return {"passed": count == expected_cases, "scenarios": expected_cases, "passed_scenarios": count}
    result = re.findall(r"^PASS_DMA (\d+)$", log, re.M)
    if result != [str(expected_cases)]:
        raise SubmissionError("missing or incomplete trusted simulation result")
    return {"passed": True, "scenarios": expected_cases}
