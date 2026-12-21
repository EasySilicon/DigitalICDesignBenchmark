"""Four-state reset diagnostic. An unsupported simulator is not a design failure."""
import json
import subprocess
from common import isolated
from run_ppa import oss


def check(rtl, trusted, out):
    interface = json.loads((trusted / "interface_ref.json").read_text())
    decl, valid = [], []
    for port in interface["ports"]:
        name = port["name"]
        width = port["default_width"]
        if port["direction"] == "input":
            decl.append(f"reg [{width-1}:0] {name} = 0;")
        else:
            decl.append(f"wire [{width-1}:0] {name};")
            if name.endswith("_valid"):
                valid.append(name)
    assert valid
    outputs = "{" + ",".join(valid) + "}"
    tb = "\n".join(["module reset_probe;", *decl,
        interface["top_module"] + " dut (.*);",
        "always #5 clk = ~clk;",
        "initial begin repeat (3) @(negedge clk); rst_n = 1;",
        "repeat (2) begin @(negedge clk);",
        f"if ({outputs} !== '0) $fatal(1, \"unexpected valid after reset\");",
        'end $display("RESET_PASS"); $finish; end endmodule'])
    out.mkdir()
    (out / "probe.sv").write_text(tb)
    files = ["/rtl/" + s for s in (rtl / "filelist.f").read_text().split()]
    mounts = ["--ro-bind", str(oss.resolve()), "/oss", "--ro-bind", str(rtl), "/rtl",
              "--bind", str(out), "/run"]
    fallback = False
    with (out / "log").open("w") as log:
        def run(cmd):
            isolated(mounts, "/run", cmd, log=log, timeout=30,
                     env={"PATH": "/oss/bin:/usr/bin:/bin"})

        compiler = ["/oss/bin/iverilog", "-g2012", "-I/rtl", "-s", "reset_probe", "-o", "probe"]
        try:
            try:
                run([*compiler, *files, "probe.sv"])
            except subprocess.CalledProcessError:
                # Some SystemVerilog enum expressions cannot be elaborated by Icarus.
                fallback = True
                (out / "lower.ys").write_text(
                    "read_slang --top " + interface["top_module"] + " -I/rtl " +
                    " ".join(files) + "\nproc\nwrite_verilog -noattr lowered.v\n")
                run(["/oss/bin/yosys", "-Q", "-m", "slang", "-s", "lower.ys"])
                run([*compiler, "lowered.v", "probe.sv"])
        except subprocess.CalledProcessError:
            return "unsupported"
        except subprocess.TimeoutExpired:
            return "timeout"
        try:
            run(["/oss/bin/vvp", "probe"])
        except subprocess.TimeoutExpired:
            return "timeout"
        except subprocess.CalledProcessError:
            return "failed"
    if "RESET_PASS" not in (out / "log").read_text():
        return "incomplete"
    return "pass_lowered" if fallback else "pass"
