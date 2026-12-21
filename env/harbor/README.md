# Shared Harbor image

## Build from a fresh checkout

On Linux x86-64, run this command at the repository root with Docker BuildKit and network access for the build. The host needs no EDA tools or Python environment.

```bash
docker build -f env/harbor/Dockerfile.full_setup -t dicd/eda:v1 .
```

The [full build](Dockerfile.full_setup) pins the Ubuntu development image by digest, checks SHA-256 for downloads and compiles the YVS fork of Verilator from source. It installs OpenROAD with OpenSTA, Yosys with slang and ABC, Icarus Verilog 14 and PyYAML from binary releases. It applies the [ORFS compatibility patch](../orfs-26q2-compat.patch) and copies the repository's ASAP7 and SRAM views. Offline smoke checks run before the image is tagged. Use `--build-arg JOBS=2` to reduce compiler parallelism on smaller machines.

### T10 gate simulation

The public build uses YVS `36ed5eb2c` for both RTL and gate simulation. The optimized T10 build used for historical measurements requires a separate source revision, `84b4ec548`. Gate compilation time can affect PPA eligibility. Use the same image for all trials in a comparison. Check the selected profile with `docker image inspect dicd/eda:v1 --format '{{index .Config.Labels "dicd.netlist.profile"}}'`.

If you have that revision in a local Git checkout, set `YVS_REPO` to its path. This build compiles both versions in Docker. A separate read-only build context supplies only the verified source archive. The two compilers can build in parallel, each using up to `JOBS` processes.

```bash
set -e
src=$(mktemp -d)
git -C "$YVS_REPO" archive --format=tar 84b4ec548f7b56ffdd31b96f3abc4f74f7820253 > "$src/netlist.tar"
docker build -f env/harbor/Dockerfile.full_setup -t dicd/eda:v1 \
  --build-arg NETLIST=84b4ec548 --build-context netlist-source="$src" .
rm "$src/netlist.tar" && rmdir "$src"
```

## Package existing tools

For an offline build with existing Ubuntu 24.04 EDA installations, use Python 3.12 and the original [packaging script](build.py). The builder takes Icarus Verilog and Yosys from the same OSS CAD Suite and uses the Ubuntu 24.04 path for `python3-yaml`. Set `TMPDIR` to a directory with space for the temporary build context. The default base is the OpenROAD Ubuntu 24.04 development image. To use an offline mirror, pass its local tag with `--base-image`.

```bash
python3 env/harbor/build.py \
  --orfs "$ORFS_ROOT" --openroad "$OPENROAD_PREFIX" --sta "$(command -v sta)" \
  --oss "$OSS_CAD_SUITE" --verilator "$VERILATOR_PREFIX" --netlist "$NETLIST_ROOT"
```

| Input | Expected layout |
| --- | --- |
| `--orfs` | Git checkout of OpenROAD-flow-scripts with the V1 compatibility patch and `flow/Makefile` |
| `--openroad` | Extracted OpenROAD distribution containing `usr/bin/openroad`, `usr/lib` and `opt/or-tools/lib` |
| `--sta` | OpenSTA executable |
| `--oss` | OSS CAD Suite 2026-09-24 with Icarus Verilog 14, Yosys, ABC and the slang plugin |
| `--verilator` | Installation prefix with `bin/verilator`, `bin/verilator_bin` and `share/verilator` |
| `--netlist` | T10 gate simulator build with `bin/verilator`, `bin/verilator_bin` and `include/` |

## Run a task

With Harbor 0.30.0 installed, the empty handoff below should return reward 0.

```bash
harbor run -p benchmark/tasks/T02 -a nop --jobs-dir ../dicd-work/harbor
```

Provision the resulting `dicd/eda:v1` image on each Docker worker. For reproducible training, distribute the same image by digest and tag it locally. Keep the task folders outside the image. The image contains public EDA helpers, ORFS scripts and technology models. Only the separate verifier receives the task's hidden tests.

Use cgroup v2 and allow 16 CPUs and 40 GiB per trial. T10 checks the verifier memory limit and restricts physical workers to four CPUs. Swap follows the container's cgroup. Allow additional Docker storage for verifier builds, routed databases and activity traces. The 20 GB task setting describes the agent workspace. Actual storage enforcement depends on the Docker storage driver.
