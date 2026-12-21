# T01 · SerDes RX comma aligner

Deliverables

| Path | Content |
| --- | --- |
| `rtl/serdes_rx_comma_aligner.sv`, `rtl/files.f` | Synthesizable DUT (single module, 31 flops) |
| `verif/tb_aligner.sv` | Self-checking testbench: bit-serial oracle + explicit scoreboard, 8 tests |
| `verif/run_tests.py`, `run.sh` | Build + regression, writes `results.json` |
| `ppa/` | Pre-optimization RTL snapshot and the yosys comparison script |

## Reproduce

```sh
./run.sh                    # default BENCH_SEED=1
BENCH_SEED=20260925 ./run.sh
python3 evaluator/public_check.py T01 .     # public smoke test (see note below)
./ppa/syn.sh                # generic-gate synthesis comparison
```

`run.sh` needs only `verilator` (5.x, `--binary --timing`), a C++ compiler and
`python3`. It rebuilds from scratch into `build/verif/`, returns nonzero when
the build or any test fails, and writes `results.json` (`tests[]` with `name`,
integer `seed`, `passed`; `tool_versions`; `elapsed_seconds`). `BENCH_SEED` is
optional (decimal or `0x` hex integer, default `1`); test seeds are derived as
`(BENCH_SEED*1000003 + idx*7919 + k) & 0x7fffffff`, and the testbench uses its
own xorshift32 generator, so a given seed reproduces identical stimulus.

Host note: the installed Verilator defaults to `OBJCACHE=ccache`, but `ccache`
is not installed here, so a plain `python3 evaluator/public_check.py T01 .`
fails in the C++ compile step ("make: ccache: No such file or directory")
before reaching any RTL. With `OBJCACHE= python3 evaluator/public_check.py T01 .`
it reports `PUBLIC_PASS T01 symbols=48`. `run.sh` sets the same empty
`OBJCACHE` itself when `ccache` is absent.

## Measured results (this workspace)

`./run.sh` (BENCH_SEED=1): 11/11 pass, about 35 s including the Verilator build.
`BENCH_SEED=20260925 ./run.sh`: 11/11 pass. Two runs with the default seed gave
identical per-test statistics.

| Test | Seed | Cycles checked | Locks | Losses | Symbols | Async resets |
| --- | --- | --- | --- | --- | --- | --- |
| train | 1007922 | 3017 | 80 | 0 | 2560 | 0 |
| payload | 1015841 | 9296 | 12 | 0 | 9216 | 0 |
| gaps | 1023760 | 13669 | 60 | 0 | 4800 | 0 |
| loss | 1031679 | 14883 | 200 | 100 | 11100 | 0 |
| slip | 1039598 | 9118 | 144 | 90 | 6822 | 0 |
| reset | 1047517 | 7367 | 259 | 0 | 3941 | 212 |
| false | 1055436 | 1285 | 20 | 0 | 342 | 0 |
| random ×3 | 1063355 / 1071275 / 1079195 | 35206 / 35843 / 38079 | 211 / 211 / 219 | 189 / 179 / 199 | 7180 / 7275 / 7867 | 86 / 100 / 98 |

## Verification environment

Every clock cycle (valid or not) the testbench compares `locked`,
`symbol_valid` and, when valid, `symbol_out` against an oracle that shares no
structure with the DUT: it consumes the stream one bit at a time, keeps a
10-bit window plus a 21-entry comma-flag history (lock = commas ending at
t, t-10, t-20), counts symbol bits and frame markers. Directed tests add a
second, constructive scoreboard: the stream generator records exactly which
symbols must appear and at which stream bit lock must rise/fall.

| Test | Acceptance | What it does |
| --- | --- | --- |
| `train` | AC-05 | Offsets 0-9 (plus 0/10/20 extra junk bits) × all 8 polarity triples; lock must rise on the slice holding the last training bit; 2 frames compared; per-phase coverage asserted |
| `payload` | AC-06 | 12 × 48 frames, random + adversarial payload (one-bit-off commas, rotated comma, all 0/1), every symbol compared |
| `gaps` | AC-07 | All phases, mixed polarities, 10-85 % random `rx_valid` gaps with garbage/comma data on invalid cycles |
| `loss` | AC-08A | 10×10 old/new phases: single missed marker tolerated and output, good marker clears it, two consecutive misses drop lock on that edge with the 2nd marker suppressed, relock at new phase |
| `slip` | AC-08A | Insert or delete 1-9 bits, loss after two expected markers, retrain with/without a gap |
| `reset` | AC-08B | 150 random + 12 directed asynchronous resets at random points in the clock period (junk, mid-training, at lock, payload, marker); outputs checked 0.2 ns after assertion, while held over clock edges with valid commas, and after release; pre-reset training remnants and a post-reset 9-bit comma tail must not lock |
| `false` | AC-05 | Near misses: 2 commas + non-comma, 11-bit and 9-bit spacing, overlapping commas, 4+ commas |
| `random` | all | 1500 random segments (junk, 3-5 commas, good/bad frames, slips, lone commas), random gaps and resets; coverage thresholds asserted |

Mutation check (run by hand, seed 1, same testbench; not part of `run.sh`):
nine hand-made mutants were all detected. Reversed bit order, slice-only
search, off-by-one phase, `symbol_valid` on invalid cycles and missing negative
comma failed all 8 tests; history zeroed on invalid cycles failed the 6 tests
that contain gaps (`train` and `payload` have none); "never lose lock" failed
`loss`, `slip`, `random`; "no real-bit qualification after reset" failed
`reset`; "no masking on the loss slice" failed `slip`, `random`. All but the
invalid-cycle mutant were run against the pre-optimization RTL.

Synthesized-netlist check (by hand, seed 1): the yosys generic-gate netlist of
the delivered RTL (`write_verilog` after `synth -flatten; abc`) passed all 8
tests in Verilator.

## Design

* `v = {rx_bits, hist}` (9 history bits + 10 new bits). The window ending at
  slice bit `j` is `v[j+9:j]`, bit 0 earliest. All ten windows are checked in
  every unlocked cycle, so commas at any phase and across slice boundaries are
  found, and lock is registered on the edge that accepts the third comma's
  last bit (including phase 0).
* Training uses one chain `(ph, cnt)` instead of per-phase flags. The two
  commas can only overlap themselves by one bit (ends 9 bits apart, same
  polarity), so at most one chain can still reach three commas; a comma at the
  chain phase extends it, any other comma restarts it, no comma clears it.
* When locked, `symbol_out <= v >> ph`, one symbol per valid slice. The same
  4-bit counter counts symbols 0-15; symbol 15 is the expected marker. `miss`
  remembers one bad marker; a second consecutive one clears `locked` and
  suppresses `symbol_valid` on that edge.
* Invalid cycles change nothing except `symbol_valid <= 0`.
* All control state has asynchronous active-low reset. `symbol_out` is a
  payload register without reset (only observable under `symbol_valid`).
* `hist_ok` stops reset-value history bits from being taken as stream bits.

### Interpretation of an underspecified case

After loss of lock the training count restarts, but the bit history is kept:
a comma whose last bit arrives after the second marker mismatch counts as a
new comma even if its first bits arrived before it (including in the rest of
the same slice). The alternative reading, "all ten bits must arrive after the
loss", differs only when a comma straddles the loss point, e.g. bit slip
followed by training that directly abuts the slipped marker. The testbench
oracle encodes the same reading, so it does not independently validate this
choice.

## PPA

No liberty/PDK is installed on this host (searched for `*.lib` / `*.lib.gz`;
`openroad` is present but has no technology data), so no area in µm², timing
or power numbers could be produced. Measured instead: yosys 0.69 generic-gate
mapping (`./ppa/syn.sh`: `synth -flatten; abc -g AND,NAND,OR,NOR,XOR,XNOR,MUX`).

| Version | Cells | Flops | Combinational cells | Longest path (gates) |
| --- | --- | --- | --- | --- |
| `ppa/serdes_rx_comma_aligner_base.sv` (two 10-bit equality compares per window) | 398 | 31 | 367 | 20 |
| `rtl/serdes_rx_comma_aligner.sv` (shared transition-vector compare) | 355 | 31 | 324 | 20 |

Optimization: because the negative comma is the complement of the positive
one, a window is a comma exactly when its nine adjacent-bit XORs match those of
the comma; the 18 XORs are shared by all ten windows (-43 cells, same depth).
Architecture choices made for area before measuring: single `(phase, count)`
chain (6 flops) instead of 20 per-phase flags, one counter shared between
training and frame counting, 9-bit history shared by search and reassembly.

## Limitations

* Simulated with Verilator only (2-state; RTL plus one generic-gate netlist
  run); no X-propagation simulation, no formal proof, no technology-mapped PPA.
* `symbol_out` is undefined until the first symbol after reset (by design).
* The loss-of-lock history interpretation above is a judgement call.
* `ppa/serdes_rx_comma_aligner_base.sv` is a comparison snapshot only and is
  not part of `rtl/files.f`.
