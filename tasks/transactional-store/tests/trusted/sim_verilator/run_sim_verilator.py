from common import *
from hashlib import file_digest
toolset=Path("/opt/rh/gcc-toolset-14")
compiler_mounts=["--ro-bind",str(toolset),str(toolset)] if toolset.is_dir() else []
GCC=str(toolset/"root/usr") if compiler_mounts else "/usr"
def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


from run_check import signature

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
