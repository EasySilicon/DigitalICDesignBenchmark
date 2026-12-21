"""Build the shared offline EDA image from installed Ubuntu 24.04 tools."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def stage(args, root):
    def install(source, dest):
        target = root / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.git'))
        else:
            shutil.copy2(source, target)

    for item in ('usr/bin/openroad', 'usr/lib', 'opt/or-tools/lib'):
        install(args.openroad / item, 'opt/openroad/' + item)
    install(args.sta, 'usr/local/bin/sta')
    for item in ('license/LICENSE.iverilog', 'bin/iverilog', 'bin/iverilog-vpi', 'bin/vvp', 'include/iverilog',
                 'libexec/iverilog', 'libexec/ivl', 'libexec/ivlpp', 'libexec/vhdlpp', 'libexec/vvp',
                 'lib/ivl', 'lib/libvvp.so.1', 'lib/libvpi.a', 'lib/libbz2.so.1.0',
                 'bin/yosys', 'bin/yosys-abc', 'bin/yosys-config', 'libexec/yosys',
                 'libexec/yosys-abc', 'share/yosys', 'lib/tcl8.6', 'lib/ld-linux-x86-64.so.2',
                 'lib/libffi.so.8', 'lib/libz.so.1', 'lib/libtcl8.6.so', 'lib/libreadline.so.8',
                 'lib/libstdc++.so.6', 'lib/libm.so.6', 'lib/libgcc_s.so.1', 'lib/libc.so.6',
                 'lib/libtinfo.so.6'):
        install(args.oss / item, 'opt/oss/' + item)
    for item in ('bin/verilator', 'bin/verilator_bin', 'share/verilator/bin', 'share/verilator/include'):
        install(args.verilator / item, 'usr/local/' + item)
    for item in ('bin', 'include'):
        install(args.netlist / item, 'opt/netlist/' + item)
    install(Path('/usr/lib/python3/dist-packages/yaml'), 'usr/lib/python3/dist-packages/yaml')
    for item in ('Makefile', 'scripts', 'util', 'platforms/common'):
        install(args.orfs / 'flow' / item, 'opt/orfs/flow/' + item)
    for item in ('vendor/asap7', 'vendor/lambdapdk_fakeram7', 'vendor/LICENSES', 'env/asap7_seq_sim.v'):
        install(ROOT / item, 'opt/dicd/' + item)
    for kit, files in {
        'benchmark_eda': ('ppa.py', 'slang_frontend.py', 'yosys_slang.py'),
        't08_eda': ('ppa.py', 'sram_libmap.txt', 'sram_map.v', 'sram_stub.v'),
    }.items():
        for name in files:
            install(ROOT / 'env/harbor/public' / kit / name, f'opt/{kit}/{name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('openroad', 'sta', 'oss', 'verilator', 'netlist', 'orfs'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--base-image', default='openroad/ubuntu24.04-dev:latest')
    parser.add_argument('--tag', default='dicd/eda:v1')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        stage(args, Path(tmp) / 'rootfs')
        revision = subprocess.check_output(["git", "-C", args.orfs, "rev-parse", "HEAD"], text=True).strip()
        subprocess.run(['docker', 'build', '--network=none', '-t', args.tag,
                        '--build-arg', 'BASE=' + args.base_image, '--build-arg', 'ORFS_REVISION=' + revision,
                        '-f', str(Path(__file__).with_name('Dockerfile')), tmp], check=True)


if __name__ == '__main__':
    main()
