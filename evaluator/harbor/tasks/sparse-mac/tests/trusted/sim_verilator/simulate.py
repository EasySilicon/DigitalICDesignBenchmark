from common import *
from hashlib import file_digest
toolset=Path("/opt/rh/gcc-toolset-14")
compiler_mounts=["--ro-bind",str(toolset),str(toolset)] if toolset.is_dir() else []
GCC=str(toolset/"root/usr") if compiler_mounts else "/usr"
def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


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


def simulate(tests, run, entries, top, scenarios, case_select):
    contract = tests / "interface_ref.sv"
    judge = tests / "sim_verilator/tb.sv"
    verilator = "/eda-tool/bin/verilator"
    env = {"VERILATOR_ROOT": "/eda-tool/share/verilator",
           "PATH": f"{GCC}/bin:/usr/bin:/bin",
           "LIBRARY_PATH": "/usr/lib/gcc/x86_64-redhat-linux/8"}
    with tempfile.TemporaryDirectory(prefix="build-", dir=run) as temporary:
        build = Path(temporary)
        mounts = [*compiler_mounts,
                  "--ro-bind", str(VERILATOR_VERSION), "/eda-tool",
                  "--ro-bind", str(run / "rtl"), "/rtl", "--bind", str(build), "/build",
                  "--ro-bind", str(contract), "/spec/interface.sv"]
        rtl = [f"/rtl/{entry}" for entry in entries]
        with (run / "compile.log").open("w") as log:
            common = [verilator, "--top-module", top, "-I/rtl", "--Mdir", "/build", "-Wno-fatal",
                      "-Werror-LATCH", "-Werror-MULTIDRIVEN"]
            for label, sources in (("expected", ["/spec/interface.sv"]), ("actual", rtl)):
                isolated(mounts, "/build", [*common, "--json-only", "--json-only-output",
                         f"/build/{label}.json", *sources], env=env, log=log, timeout=120)
            expected = signature(build / "expected.json", top)
            if not expected or expected != signature(build / "actual.json", top):
                raise SubmissionError("top-level ports differ from the public interface")
            isolated([*mounts, "--ro-bind", str(judge), "/judge/tb.sv"], "/build",
                     [verilator, "--binary", "--timing", "--top-module", "tb", "-I/rtl",
                      "--Mdir", "/build", "-j", "2", "-Wno-fatal", "-CFLAGS", "-std=c++20",
                      *rtl, "/judge/tb.sv"],
                     env=env, log=log, timeout=450)
        simulation_log = run / "simulation.log"
        executable = [*compiler_mounts,
                      "--ro-bind", str(build / "Vtb"), "/check"]
        with simulation_log.open("w") as log:
            try:
                isolated(executable, "/", ["/check"], log=log, timeout=120)
            except subprocess.CalledProcessError:
                passed = 0
                if case_select:
                    details = run / "scenarios"
                    details.mkdir()
                    for index in range(scenarios):
                        receipt = details / f"{index:03d}.log"
                        with receipt.open("w") as case_log:
                            try:
                                isolated(executable, "/", ["/check", f"+case={index}"],
                                         log=case_log, timeout=40)
                            except subprocess.CalledProcessError:
                                continue
                        if re.findall(r"^PASS (\d+)\s*$", receipt.read_text(), re.M) != ["1"]:
                            raise SubmissionError(f"missing trusted receipt for scenario {index}")
                        passed += 1
                return {"scenarios": scenarios, "passed_scenarios": passed,
                        "all_passed": False, "case_select": case_select}
    transcript = simulation_log.read_text()
    if re.findall(r"^PASS (\d+)\s*$", transcript, re.M) != [str(scenarios)]:
        raise SubmissionError("missing or incomplete trusted simulation receipt")
    cycles = re.findall(r"^PERF_CYCLES (\d+)\s*$", transcript, re.M)
    if len(cycles) != 1 or int(cycles[0]) <= 0:
        raise SubmissionError("missing trusted performance workload cycle count")
    return {"scenarios": scenarios, "passed_scenarios": scenarios,
            "all_passed": True, "perf_cycles": int(cycles[0])}


def tree_hash(directory):
    return {file.relative_to(directory).as_posix(): digest(file)
            for file in sorted(directory.rglob("*")) if file.is_file()}
