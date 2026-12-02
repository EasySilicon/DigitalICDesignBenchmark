"""Keep existing T10 graph elaboration and retry unsupported SV through slang."""
import re
import shlex
import hashlib
import tempfile
from pathlib import Path
from subprocess import TimeoutExpired
if __package__:
    from . import t10_structure_check as frozen
    from .slang_frontend import yosys_command
else:
    import t10_structure_check as frozen
    from slang_frontend import yosys_command


_READ_VERILOG = re.compile(
    r"read_verilog -sv (?P<sources>.*?)(?=; hierarchy -top )")
_HIERARCHY_TOP = re.compile(
    r";\s*hierarchy\s+-top\s+(?P<top>[A-Za-z_][A-Za-z0-9_$]*)\b")
_MODULE = re.compile(r"^\s*module\s+(?:automatic\s+)?([A-Za-z_][A-Za-z0-9_$]*)\b",
                     re.MULTILINE)
_HEADER_IMPORT = re.compile(r"\s*import\s+[^;]+;")
_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_PARAMETER = re.compile(r"\bparameter\b")
_UNPACKED_PORT = re.compile(
    r"\b[A-Za-z_][A-Za-z0-9_$]*\s*(?:\[[^\]]*\]\s*)+(?=[,)=])")
_PASSIVE_DIRECTIVE = re.compile(
    r"^[ \t]*`(?:timescale[ \t]+[^`\r\n]+|default_nettype[ \t]+[a-z][a-z0-9]*)[ \t]*$",
    re.MULTILINE,
)
SLANG_NETLIST_TIMEOUT_SECONDS = 600


def _module_header_bounds(text: str, declaration: re.Match) -> tuple[int, int]:
    port_start = declaration.end()
    while package_import := _HEADER_IMPORT.match(text, port_start):
        port_start = package_import.end()
    return port_start, text.find(";", port_start)


def _staged_slang_reads(script: str, *, interface_dir: Path) -> str | None:
    """Keep source-level PE identities by loading leaves before their parents.

    Slang's monolithic ``--keep-hierarchy`` elaboration specializes a generated
    leaf once for every hierarchical path.  That is correct elaboration, but
    it hides the fact that 256 generated instances came from one PE module.
    Loading a leaf file before its parent makes the already-loaded leaf an
    external module during parent elaboration, preserving its common identity
    for the structural checker. Packages and multi-module library files remain
    source dependencies of each read, so helpers specialize in their consumer's
    context. A final top-level source may also contain local helper modules,
    provided the requested hierarchy top is explicit; other ambiguous layouts
    retain the conservative monolithic fallback.
    """
    match = _READ_VERILOG.search(script)
    if match is None:
        return None
    try:
        sources = [Path(source) for source in shlex.split(match.group("sources"))]
        modules = []
        declared_names = set()
        top_match = _HIERARCHY_TOP.search(script)
        if top_match is None:
            return None
        hierarchy_top = top_match.group("top")
        for index, source in enumerate(sources):
            text = _COMMENTS.sub("", source.read_text())
            names = _MODULE.findall(text)
            if len(set(names)) != len(names) or declared_names.intersection(names):
                return None
            declared_names.update(names)
            if not names or (len(names) > 1 and index < len(sources) - 1):
                # A source file is a compilation unit, not necessarily one
                # module. Keep packages and collections of arithmetic helpers
                # available without eagerly elaborating their default tops.
                # The same source is supplied intact at each consumer stage.
                if hierarchy_top in names:
                    return None
                modules.append((None, source, True))
                continue
            if len(names) == 1:
                stage_top = names[0]
            elif index == len(sources) - 1 and len(sources) > 1 and \
                    hierarchy_top in names:
                # A conventional top-level source often contains a small
                # helper module beside the actual top.  Rejecting that layout
                # forces Slang to specialize a large generated PE once per
                # hierarchical path, turning a seconds-long structural read
                # into a many-minute, multi-gigabyte elaboration.
                stage_top = hierarchy_top
            else:
                return None
            # Loading a parameterized helper on its own converts it into a
            # default-specialized RTLIL module. Later reads see that external
            # module, which no longer accepts parameter overrides or preserves
            # the original unpacked-array port shape. Keep generic sources
            # with every consumer read instead of pre-elaborating them. This
            # also applies to stateful tiles: their parameters and registers
            # must be elaborated in their parent's context, while a previously
            # loaded PE can retain its common identity across tile instances.
            # The requested design top may itself expose configuration
            # parameters; it has no parent that could override a preloaded
            # default, so elaborate it normally after its PE dependencies.
            parameterized = _PARAMETER.search(text) is not None
            # External RTLIL modules expose packed bit vectors, so a staged
            # read cannot reconstruct an unpacked array port's SV type either.
            # Elaborate those wrappers together with their parents as well.
            declaration = _MODULE.search(text)
            port_start, header_end = _module_header_bounds(text, declaration)
            if header_end < 0:
                return None
            array_ports = _UNPACKED_PORT.search(text, port_start, header_end) is not None
            generic = (stage_top != hierarchy_top and len(names) == 1
                       and (parameterized or array_ports))
            modules.append((stage_top, source, generic))
    except (OSError, ValueError):
        return None
    reads = []
    staged_modules = []
    libraries = [source for _, source, generic in modules if generic]
    for name, source, generic in modules:
        if generic:
            continue
        # Retain helper hierarchy inside the first PE as well. Flattening a
        # large arithmetic helper here can make later cone analysis needlessly
        # expensive; the existing checker already understands retained children.
        keep = "--keep-hierarchy " if reads or libraries else ""
        # Imported RTLIL ports can differ from SV positional declaration order.
        # Re-supply the original declarations and blackbox previously loaded
        # modules for this read only. Slang binds ports from source while the
        # real elaborated bodies and shared module identities remain intact.
        prior_sources = [path for _, path in staged_modules]
        blackboxes = "".join(" --blackboxed-module " + shlex.quote(kind)
                             for kind, _ in staged_modules)
        reads.append("read_slang " + keep + "--top " + name +
                     " --compat=vcs -D SYNTHESIS --ignore-assertions " +
                     " ".join(shlex.quote(str(path))
                              for path in [*libraries, *prior_sources, source]) + blackboxes)
        if source == modules[-1][1]:
            continue
        # Supplying full blackboxed bodies also exports internal loop variables
        # as bogus cell parameters in some Slang versions. Only the original
        # interface declaration is needed to resolve source-level port order.
        text = _COMMENTS.sub("", source.read_text())
        declaration = _MODULE.search(text)
        port_start, end = _module_header_bounds(text, declaration)
        if re.search(r"`[A-Za-z_]", _PASSIVE_DIRECTIVE.sub("", text)):
            return None
        header = text[:end + 1]
        port_header = text[port_start:end]
        if "(" in port_header and not re.search(r"\b(input|output|inout)\b", port_header) \
                and not re.search(r"\(\s*\)", port_header):
            return None
        interface_dir.mkdir(parents=True, exist_ok=True)
        # Preserve compilation-unit state for the source read after the stub.
        trailing_directives = _PASSIVE_DIRECTIVE.findall(text, end + 1)
        stub_text = "\n".join([header, "endmodule", *trailing_directives]) + "\n"
        digest = hashlib.sha256(stub_text.encode()).hexdigest()[:16]
        stub = interface_dir / f"{name}-{digest}.sv"
        stub.write_text(stub_text)
        staged_modules.append((name, stub))
    if not reads or modules[-1][2]:
        return None
    return "; ".join(reads) + script[match.end():]


def inspect(submission):
    command = yosys_command()
    original = frozen.subprocess.run
    used_slang = False
    interfaces = tempfile.TemporaryDirectory(prefix="ic_bcmk_t10_interfaces_")

    def run(args, *values, **options):
        nonlocal used_slang
        if args and args[0] == 'yosys' and '-p' in args and \
                _READ_VERILOG.search(args[args.index('-p') + 1]):
            try:
                first = original(args, *values, **options)
            except TimeoutExpired:
                # A supported SV construct may cause pathological native
                # frontend elaboration rather than a clean syntax error.
                # subprocess.run has already terminated that process; retry
                # the same design through the staged Slang frontend.
                first = None
            if first is not None and first.returncode == 0:
                return first
            used_slang = True
            args = list(args)
            index = args.index('-p') + 1
            staged = _staged_slang_reads(args[index], interface_dir=Path(interfaces.name))
            if staged is not None:
                args[index] = staged
            else:
                args[index] = args[index].replace('read_verilog -sv ',
                    'read_slang --keep-hierarchy --top ' + frozen.TOP +
                    ' --compat=vcs -D SYNTHESIS --ignore-assertions ', 1)
            args = [*command, *args[1:]]
        if used_slang and args and args[0] in {'yosys', command[0]} and 'timeout' in options:
            # Shared PE elaboration can still leave a large result-storage
            # controller to lower and serialize, then normalize or flatten.
            options['timeout'] = max(options['timeout'], SLANG_NETLIST_TIMEOUT_SECONDS)
        return original(args, *values, **options)

    try:
        frozen.subprocess.run = run
        result = frozen.inspect(submission)
        result['hdl_frontend'] = 'slang' if used_slang else 'builtin'
        result['slang_available'] = True
        return result
    finally:
        frozen.subprocess.run = original
        interfaces.cleanup()
