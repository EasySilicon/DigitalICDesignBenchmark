import json,os,re,sys,stat,subprocess,tempfile
from pathlib import Path,PurePosixPath
VERILATOR_VERSION=Path(os.environ['VERILATOR_HOME'])
class SubmissionError(Exception):pass
def valid_relative(name):
    path = PurePosixPath(name)
    return bool(re.fullmatch(r"[A-Za-z0-9_.-][A-Za-z0-9_./-]*", name)
                and not path.is_absolute() and ".." not in path.parts)


def validate_sv(file, root):
    raw = file.read_text()
    if re.search(r"(?i)\b(?:translate_(?:off|on)|full_case|parallel_case)\b", raw):
        raise SubmissionError(f"unsupported synthesis pragmas in {file.name}")
    text = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', lambda m:
                  m[0] if m[0].startswith('"') else " ", raw, flags=re.S)
    directives = ("timescale", "default_nettype", "include", "define", "undef",
                  "ifdef", "ifndef", "elsif", "else", "endif", "resetall")
    macros = {match[1] for source in root.rglob("*") if source.is_file()
              for match in re.finditer(r"(?m)^\s*`define\s+(\w+)", source.read_text())}
    if re.search(r'(?i)\b(?:bind|config|library|protect|assume|restrict|cover|assert|anyconst|anyseq|allconst|allseq|initstate)\b|DPI-|\x60\x60|\x60"', text):
        raise SubmissionError(f"unsupported SystemVerilog construct in {file.name}")
    tool_names = {"SYNTHESIS", "VERILATOR", "VERILATOR_COVERAGE", "VCS", "SYNOPSYS",
                  "YOSYS", "FORMAL", "ICARUS", "__ICARUS__", "QUESTA", "MODEL_TECH"}
    for name in re.findall(r"`(?:ifdef|ifndef|elsif|undef)\s+(\w+)", text):
        if name not in macros or name.upper() in tool_names:
            raise SubmissionError(f"conditional macro must be candidate-defined and tool-independent: {name}")
    for directive in re.findall(r"`([A-Za-z_]\w*)", text):
        if directive not in directives and (directive not in macros or directive.upper() in tool_names):
            raise SubmissionError(f"unsupported directive {directive}")
    for include in re.findall(r'`include\s+"([^"]+)"', text):
        if (not valid_relative(include) or not (root / include).is_file()
                or Path(include).suffix not in (".sv", ".svh", ".v", ".vh")):
            raise SubmissionError(f"include must resolve within rtl/: {include}")
    if len(re.findall(r"`include\b", text)) != len(re.findall(r'`include\s+"[^"]+"', text)):
        raise SubmissionError("include requires a literal relative path")
    for call in re.findall(r"\$[a-zA-Z_][\w$]*", text):
        if call not in ("$clog2", "$bits", "$signed", "$unsigned", "$size", "$left", "$right",
                        "$low", "$high", "$dimensions", "$unpacked_dimensions", "$countones",
                        "$onehot", "$onehot0", "$isunknown", "$cast"):
            raise SubmissionError(f"unsupported system function {call}")


def isolated(mounts, cwd, command, *, env=None, log=None, timeout=120):
    roots = []
    for name in ("/usr", "/bin", "/lib", "/lib64"):
        if Path(name).exists():
            roots.extend(("--ro-bind", name, name))
    for name in ("python3", "ld"):
        alias = Path("/usr/bin") / name
        alternative = "/etc/alternatives/" + name
        if alias.is_symlink() and os.readlink(alias) == alternative:
            target = alias.resolve()
            if "/usr" not in (str(parent) for parent in target.parents):
                raise SubmissionError(f"cannot expose tool alias {name} in sandbox")
            roots.extend(("--symlink", str(target), alternative))
    setting = ["--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp"]
    for key, value in (env or {}).items():
        setting.extend(("--setenv", key, value))
    args = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            *roots, "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            *mounts, *setting, "--chdir", cwd, "--", *command]
    return subprocess.run(args, check=True, stdout=log, stderr=subprocess.STDOUT if log else None,
                          timeout=timeout, env={})
