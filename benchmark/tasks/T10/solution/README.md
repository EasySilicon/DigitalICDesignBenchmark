# T10 — `npu_systolic_matmul_16x16`

Multi-precision 16×16 systolic matrix multiplier, `C[16][16] = A[16][64] × B[64][16]`,
ten element formats (INT8, INT16, FP16, BF16, FP8-E4M3, FP8-E5M2, FP4-E2M1 and the
three MX block-scaled variants), four-slot row output with back-pressure.

## Layout of the submission

| path | content |
|---|---|
| `rtl/files.f` | RTL file list (relative to `rtl/`) |
| `rtl/npu_systolic_matmul_16x16.sv` | top: input protocol, skew/de-skew shell, compaction, output FIFO |
| `rtl/mm_tile.sv` | one tile = 4×4 `mm_pe` (16 identical tiles) |
| `rtl/mm_pe.sv` | the processing element (the module measured for PPA) |
| `rtl/mm_csa.sv` | parameterised 3:2 carry-save reduction tree used inside the PE |
| `verif/mmlib.py` | independent exact (big-integer) reference model + encoders |
| `verif/tests.py` | stimulus generators (random + directed) |
| `verif/tb_mm.sv` | script-driven Verilator bench, cycle-accurate event log, hold/reset checks |
| `verif/check_log.py` | scoreboard: numerics, ids, row order, protocol, latency, throughput |
| `verif/run_all.py`, `run.sh` | non-interactive regression, writes `results.json` |

## Reproducing

```sh
./run.sh                    # default BENCH_SEED=1
BENCH_SEED=7 ./run.sh       # any integer seed; streams are a pure function of (test, seed)
env OBJCACHE= python3 evaluator/public_check.py T10 .     # supplied public check
```

`run.sh` builds the bench with Verilator into `build/run_<seed>/` (nothing is
downloaded, no pre-built object is reused), runs every stream, checks every log
and writes `results.json`. Exit status is nonzero if the build or any test fails.
It needs `verilator` (5.x, `--binary --timing`), `g++`, `python3` (standard library only).

Environment note: the Verilator installed in this sandbox defaults to
`OBJCACHE=ccache`, and `ccache` is not installed. `run_all.py` clears `OBJCACHE`
itself when `ccache` is missing; the supplied public check has to be started
with `OBJCACHE=` as shown above, otherwise its compile step fails with
`make: ccache: No such file or directory` before any RTL is exercised.

## Tests (`verif/tests.py`, 17 streams + the build step)

Every stream is checked lane by lane against `mmlib.Block.expected()`, an exact
integer evaluation of the dot products that shares no code with the RTL, and
(24 sampled blocks per stream) against the public `matmul_oracle.py` when it is
present under `benchmark/tasks/T10/public`.

| test | content |
|---|---|
| `single` | one isolated block per mode, latency limits checked |
| `st_m0` … `st_m9` | 64 (256 for the 4-beat modes) back-to-back blocks of one mode: no input bubble, steady 1/2/4 valid slots per cycle from the 64th edge, first-row ≤ 64 / last-row ≤ 80 edges; includes special-value, all-code and integer-extreme blocks; metadata scrambled after the first beat |
| `mix` | 512 back-to-back blocks with random mode changes (all 4↔8↔16 beat transitions) |
| `corner` | NaN/±inf/inf−inf/0·inf blocks, massive-cancellation blocks, probes at exactly ±MAX_F32 and one unit beyond, MX scale 255 (NaN) and extreme scales |
| `exact` | public-style all-ones / single ±1 blocks for every mode and single-product blocks (both signs, normal and subnormal) whose result must be bit-exact |
| `bp_fp4` | 4-beat modes with periodic and random `out_ready` stalls (FIFO full, credit stall) |
| `bp_rst` | asynchronous resets in the middle of blocks / with rows in flight, truncated blocks |
| `rand_bp` | random gaps, random back-pressure, resets, all modes |

Scoreboard rules: block id and row order per block, no output before the last
beat, no output of pre-reset blocks after a reset, `in_ready` high inside a
block, outputs stable while `out_valid && !out_ready`, `out_valid == 0`
immediately after asynchronous reset, no X on control outputs, INT64 results
exact, float results: qNaN / ±inf class exact, finite results within the
specified bound **and** equal to the exact sum truncated toward zero (so any
representable sum must be returned bit-exactly).

Measured with the delivered RTL: `./run.sh` (seed 1) 18/18 entries pass
(`results.json`), 17 streams = 2,496 complete blocks / 634,816 checked result
lanes; a second seed (2) was run on 12 of the streams with the previous PE
revision (v3d below), all pass; the supplied public
check prints `PUBLIC_PASS T10 blocks=249 continuous_input=1 four_row_slots=1`.

## Design

**Array.** Output-stationary systolic array: A rows travel left→right, B columns
top→bottom, one forwarding register per hop inside each PE; PE(r,c) owns
`C[r][c]`. The top instantiates 16 identical `mm_tile`, each 16 identical
`mm_pe`. A 15-bit token `{valid, first, last, mode, a_scale}` rides with the A
operand and the 8-bit `b_scale` with the B operand, so a PE needs no global
control and consecutive blocks of different modes overlap freely in the array.

**Exact accumulation.** The numeric contract (error bound relative to Σ|ab|,
exact overflow decision against MAX_F32, exact INT64) is met by not rounding at
all inside the dot product: each PE keeps a 584-bit two's-complement fixed-point
accumulator (bit 0 = 2^-286, enough for the smallest MX-E5M2 product and the
largest MX product sum), stored in carry-save form so the feedback loop holds
only a 6:2 compressor. After the last beat the value is resolved once
(per-chunk adders + chunk-level carry look-ahead), the top non-sign chunk pair
is selected, normalised and packed. The conversion truncates the exact
magnitude toward zero; ±inf is produced exactly when the exact sum exceeds
MAX_F32, NaN/inf operands are tracked by three sticky flags.

**PE pipeline (10 stages, each sized for 1 ns in ASAP7 RVT slow corner).**
P0 operand select and block-scale exponent · P1 Baugh-Wooley partial products +
3:2 trees (4 shared 17×17 multipliers; INT8 reuses them plus four 9×9), FP8/FP4
small products · P2 product carry-propagate adds, fine lane shift ·
P3 coarse lane placement + lane carry-save tree · P4 beat sum → four
accumulator slots · P5 slot placement + carry-save accumulate · P6 per-chunk
add and carry look-ahead · P7 sign / top-chunk window / sticky · P8 normalise ·
P9 pack. The 64-bit local result is a registered 38-bit value plus one
sign-extension flag (the upper 26 bits are identical in every mode).

**Top level.** Input register → row/column skew chains → array → column
de-skew chains (39 bits per result) → row-group select → order-preserving
compaction → 62-entry × 4-slot output FIFO. `in_ready` is a credit rule
(`in_blk | fifo_count ≤ 5`): a block is only started when every row that is or
may be in flight still fits into the FIFO, so `in_ready` never drops inside a
block and nothing in the array ever has to stall. Timing, with T the edge that
accepts the last beat: row r is visible on the output at edge T+27+r when not
back-pressured (first row 27 ≤ 64, last row 42 ≤ 80). Non-PE state is about
256 k bits (FIFO 160 k, de-skew 75 k, skew 18 k, input register and tokens 3 k),
below the 262,144-bit limit before the shell-hop allowance.

## PPA work (single PE `mm_pe`, ASAP7 RVT, 1 GHz, supplied helper)

Commands (a fresh output directory per attempt):

```sh
python3 /opt/benchmark_eda/ppa.py T10 --top mm_pe --stage synth --output /workspace/eda_synth_N
python3 /opt/benchmark_eda/ppa.py T10 --top mm_pe --num-cores 8 --output /workspace/eda_route_N
```

Pre-layout numbers are OpenROAD STA on the synthesised netlist without wires
(`build/sta.tcl`); routed numbers are the helper's `result.json`.

| version | change | synth area µm² | pre-layout WNS | routed area µm² | routed setup slack | DRC |
|---|---|---|---|---|---|---|
| v1 | 4-stage PE, CPA in the accumulator loop, behavioural multipliers | 5324 | −2454 ps | (run `eda_route_1` aborted: stuck in floorplan timing repair) | — | — |
| v2 | 8-stage pipeline, chunked accumulator | 5612 | −248 ps | — | — | — |
| v3a | Baugh-Wooley + explicit 3:2 trees, carry-save accumulator, carry-select CPAs, chunk carry look-ahead | 5289 | −86 → −13 ps | — | — | — |
| v3b | lane pre-shift moved into P2 (`eda_route_2`) | 5446 | +70 ps | 5763.7 | **−94.5 ps** | 0 |
| v3c | sign-extension-free lane tree (inverted sign bit + one popcount correction row), exact negative conversion (`eda_route_3`) | 5381 | ≈0 ps | 5684.7 | **+14.8 ps** | 0 |
| v3d | top-chunk sign/fill flags precomputed in P6 (`eda_route_4`) | 5371 | — | 5729.6 | **+23.9 ps** | 0 |
| **v3e (delivered)** | chunk carry generate as a balanced depth-5 (g,p) tree instead of byte adders (`eda_route_5`) | 5386 | +95 ps | 5780.5 | **+54.6 ps** (delay 0.945 ns, hold +48 ps) | 0 |

Findings that drove the changes:

* v1 violated every stage; a simple gate is ≈40 ps, a full-adder level ≈90 ps and
  a 32-bit carry-propagate add ≈550 ps in this corner, so every stage was
  rebuilt around ≤ 6 full-adder levels or one ≤ 16-bit carry chain.
* The routed v3b run failed only in P3: synthesis merged the identical
  sign-extension columns of the lane tree, so single `FAx1` outputs (one drive
  strength only) drove up to a dozen columns and cost 100–200 ps each after
  placement. v3c removes sign extension from the tree altogether, which fixed the
  path and also saved area.
* The routed v3c critical path was the accumulator sign (8-bit increment of the
  top chunk) feeding the window select in P7; v3d registers the sign and the
  top-chunk fill flags for both carry-in values instead.
* The routed v3d critical path was the 584-bit carry look-ahead of P6, where
  synthesis had built the per-chunk carry-out from byte adders as OR chains
  (14 logic levels); v3e states it as an explicit balanced tree (11 levels).
* Routed area grew slightly from v3c to v3e (5685 → 5781 µm², +1.7 %) although
  the synthesised area is the same within 0.1 %: the flow's timing repair runs
  with a 175 ps setup margin and inserts different amounts of buffering. v3e
  was kept because area × delay is the lowest of the three (5465 vs 5593 and
  5601 µm²·ns) and it has the largest setup margin.

Power was not measured by the helper (`power_status: not_measured`).

## Known limitations

* Timing closure is demonstrated for one PE with the supplied flow and its
  default layout seed (11); the setup margin is 55 ps and routed slack moved by
  tens of ps between runs of near-identical netlists. The 256-PE top level
  was not placed and routed; its non-PE logic (FIFO write/read muxes, compaction)
  was not timed.
* Finite float results are the exact sum truncated toward zero, not rounded to
  nearest. This is inside the specified error bound and exact for representable
  sums, but differs from a round-to-nearest reference by up to one ulp.
* Exact sums whose magnitude is below 2^-149 return a signed zero (sign of the
  exact sum); an exact zero sum returns +0.
* The verification is simulation only (Verilator, 2-state); no formal proof,
  no gate-level simulation. Modes 10–15 are not exercised (reserved).
* Back-pressure costs input throughput early: a new block is only accepted
  while at most 5 FIFO entries are occupied, which is conservative.
* `verif/check_log.py` cross-checks against the public oracle only if
  `benchmark/tasks/T10/public/matmul_oracle.py` is present; otherwise only the
  independent model is used.
