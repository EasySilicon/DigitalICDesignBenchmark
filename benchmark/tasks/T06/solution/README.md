# T06 · AXI4-Lite to APB4 bridge

Top module `axi4lite_to_apb4_bridge` (`rtl/axi4lite_to_apb4_bridge.sv`, listed in
`rtl/files.f`): single clock, asynchronous active-low `rst_n`, 32-bit AXI4-Lite
slave, APB4 master with a 16-bit `PADDR`.

## Layout

| Path | Content |
| --- | --- |
| `rtl/axi4lite_to_apb4_bridge.sv`, `rtl/files.f` | synthesizable design (one file, no macros, no parameters) |
| `run.sh` | non-interactive regression entry point, writes `results.json` |
| `verif/tb_bridge.sv` | self-checking testbench: AXI master, APB slave, scoreboard, checkers, coverage |
| `verif/run_tests.py` | regression driver called by `run.sh` |
| `verif/mutants.py` | optional mutation check of the testbench (43 injected RTL bugs) |
| `verif/formal/` | optional SymbiYosys proof (`bridge_formal.sv`, `bridge.sby`, `run_formal.sh`) |
| `ppa/` | PPA proxy script and generator of the comparison variants (written to `build/ppa/variants/`) |
| `results.json` | output of the last `./run.sh` |

## Reproduction

```sh
./run.sh                      # default seed 20260925
BENCH_SEED=1234 ./run.sh      # every test seed is derived from BENCH_SEED
T06_FORMAL=1 ./run.sh         # additionally run the formal proof (needs sby + yices)
python3 evaluator/public_check.py T06 .     # public smoke test
python3 verif/mutants.py [seed]             # mutation check (Icarus Verilog)
verif/formal/run_formal.sh                  # formal proof / BMC / cover
ppa/run_ppa.sh                              # area / depth proxy table
```

`run.sh` needs `python3` and `verilator` (required). `iverilog`/`vvp` and `yosys`
are used when present (4-state cross-simulation, synthesizability check,
post-synthesis netlist simulation); a missing optional tool is listed under
`notes` in `results.json` and its steps are not reported as tests. Nothing is
downloaded and no pre-existing build is used (`build/` is recreated on each run).
The exit status is non-zero if any executed step fails.

* `BENCH_SEED` (optional, integer, default **20260925**). Directed tests receive
  the seed itself; each randomized test receives seeds derived from it by a
  fixed integer hash (`derive_seed` in `verif/run_tests.py`). The testbench uses
  its own xorshift generators (no `$urandom`), so a given seed produces the same
  stimulus and the same statistics on Verilator and Icarus, run after run.
* A non-integer `BENCH_SEED` aborts with exit status 2 before anything runs.
* `results.json` contains `tests` (`name`, integer `seed`, `passed`,
  `elapsed_seconds`, `detail`; unique by name+seed), `tool_versions`,
  `elapsed_seconds`, the seed used and `notes`.

Host note: the Verilator installed here wraps the C++ compiler in `ccache`,
which is not installed on this machine. `run.sh` sets `OBJCACHE=` (empty) when
`ccache` is absent. Running `evaluator/public_check.py` by hand on this host
needs the same: `OBJCACHE= python3 evaluator/public_check.py T06 .`

## Design

### Structure

* **Request buffers** — one-deep AW (`addr[15:2]`, "not decodable" flag, prot),
  W (data, strobe) and AR buffers, each with its own valid flag.
  `xREADY = rst_n & ~buffer_valid`, so every channel is accepted independently
  of the others (AW first, W first or together).
* **APB sequencer** — `psel/penable/pwrite` flops: IDLE → SETUP (exactly one
  cycle) → ACCESS (held until `PREADY`). `PREADY`, `PSLVERR` and `PRDATA` are
  only looked at in ACCESS; `PREADY` during SETUP is ignored.
* **The buffers drive the APB bus directly.** `PADDR`/`PPROT` are a 2:1 mux of
  the AW and AR buffers selected by the direction flop, `PWDATA`/`PSTRB` are
  the W buffer gated with the direction flop (zero for reads). A buffer is
  released when its transaction has turned into a response, so the payload is
  stable for the whole transfer without a second copy.
* **Response registers** — `BVALID/BRESP` and `RVALID/RRESP/RDATA`, held until
  the ready handshake. A direction is not served again while its response
  register is occupied, so a stalled response can never be overwritten; the
  next request of that direction may already wait in the request buffer.
* **Arbitration** — in an idle cycle a complete write (AW and W buffered, B
  free) and a read (AR buffered, R free) compete; a one-bit pointer gives
  priority to the direction that was *not* served last, writes first after
  reset. Requests that need no APB access take a turn like any other.
* **Decode** — an address is valid iff `addr[31:16]==0 && addr[1:0]==0`.
  Invalid → `DECERR`, no APB access, `RDATA=0`. Valid write with `WSTRB==0` →
  `OKAY`, no APB access. Otherwise `PSLVERR` at the committing ACCESS cycle →
  `SLVERR` (and `RDATA=0`), else `OKAY`.
* **Reset** — all valid/control flops (19) have asynchronous reset: buffered
  requests, response valids, `PSEL/PENABLE`, the priority pointer. The READY
  outputs are additionally forced low while `rst_n` is low, so no handshake can
  be observed during reset; they rise with the release and the first rising
  clock edge after release is a normal cycle.

Timing: a request accepted at clock edge *n* is granted at edge *n+1*, is in
SETUP after it, in ACCESS after edge *n+2*, and its response is visible after
the committing edge (3 cycles after acceptance with zero wait states). All
bridge outputs come from flops through at most one gate.

### Interpretation choices (where the task text leaves room)

1. **Invalid address with `WSTRB==0`** returns `DECERR` (address decode takes
   precedence over the zero-strobe shortcut).
2. **READY during reset is low.** The task only requires that nothing is
   accepted or issued; gating READY makes that true for any observer that
   counts `VALID && READY` at clock edges.
3. **"At most one transaction per direction may await response"** is
   implemented as: no new APB transfer/response of a direction while its
   response register is still occupied. A following request may be accepted
   into the (empty) request buffer meanwhile, it just is not executed.
4. **Round robin counts every served request**, including `DECERR` and
   zero-strobe writes that never reach APB.
5. **Payload storage is not reset** (address, prot, write data, read data — 98
   flops). It is only observable under a valid flag that *is* reset, as the
   shared rules allow. Consequence: `RDATA`, `PADDR`, `PPROT` hold stale/unknown
   values while their valid/select is low (`PWDATA`/`PSTRB` are zero whenever
   no write transfer is running).
6. `PWDATA` is driven to zero during read transfers.

## Verification

`verif/tb_bridge.sv` is written from the task text only. It contains

* five independent AXI channel drivers (per-item idle gaps for AW, W, AR;
  per-cycle random `BREADY`/`RREADY` with programmable probability, 0 % for
  hard stalls); idle payload buses carry random garbage;
* an APB slave that commits only on `PSEL && PENABLE && PREADY`, with a
  programmable 0–15 cycle wait, random `PRDATA`/`PSLVERR`, and garbage
  (including `PREADY=1` during IDLE/SETUP and `PSLVERR=1` during waits) outside
  the committing cycle;
* a scoreboard fed only by observed AXI handshakes that predicts every APB
  transfer (direction, `PADDR`, `PWDATA`, `PSTRB`, `PPROT`) and every response
  (`BRESP`, `RRESP`, `RDATA`), and flags ghost, duplicated, missing or early
  responses and transfers;
* protocol checkers: one SETUP cycle, ACCESS held to `PREADY`, payload stable
  from SETUP to the end of ACCESS, `PENABLE` only with `PSEL`, B/R valid and
  payload stable under backpressure, no transfer of a direction while its
  response is outstanding, READY reflecting only the channel's own buffer;
* an arbitration reference (priority pointer, tie-break, starvation bound, "no
  idle cycle with an eligible request");
* reset checkers: 0.5 ns after an asynchronous assertion (no clock edge) all of
  `BVALID/RVALID/PSEL/PENABLE` and the READY outputs must be low, they stay low
  on clock edges during reset, release produces no activity, and anything that
  appears afterwards without a new request is a ghost;
* a liveness watchdog and functional coverage counters with enforced goals in
  the directed tests.

| Test | Content | AC |
| --- | --- | --- |
| `directed_basic` | all 16 strobe patterns, all 8 prot values on both directions, aperture corners `0x0`/`0xFFFC`, unaligned / out-of-range addresses (each single high address bit 16..31), invalid+zero-strobe, SLVERR with and without waits, error not sticky | 32, 33, 34 |
| `directed_order` | AW leading W and W leading AW by 1..20 cycles, simultaneous, half a write parked while reads flow, write-first after reset, strict W/R alternation under continuous two-way load (with 0 and 0..5 waits), one-sided streams, no starvation while the other response is stalled, tie-break in both pointer states | 35 |
| `directed_wait` | every wait length 0..15 with requests arriving during the transfer and with fully stalled B/R (second request of the direction must not run) | 36 |
| `directed_reset` | 16 passes with different reset offsets/widths (inside one clock period and across edges): isolated AW, isolated W, buffered AR, write/read SETUP, write/read ACCESS, the committing cycle, stalled B+R with parked requests, stalled DECERR responses, master holding VALID through reset; each followed by a ghost check and a normal write+read | 37 |
| `random_fast`, `random_mixed`, `random_backpressure`, `random_slow_slave`, `random_aw_lag`, `random_w_lag`, `random_knobs` | constrained-random traffic (about 20 % invalid addresses, 10 % zero strobes) under seven delay/backpressure/error profiles | 32–36 |
| `random_reset` | random traffic with an asynchronous reset at a random point of every batch | 37 |

### Results (`./run.sh`, default seed 20260925)

**77 of 77 steps passed**, 42.9 s wall clock (the delivered `results.json`):

* Verilator lint `-Wall` on the RTL: clean.
* Verilator: 4 directed tests + 8 randomized tests × 6 seeds (52 runs). Summed
  over these runs: 693,349 AW / 693,340 W / 702,310 AR handshakes, 455,732 APB
  writes, 546,499 APB reads, 5,939 asynchronous resets.
* Icarus Verilog (4-state) on the RTL: all 12 tests, 1 seed each.
* Post-synthesis: Yosys gate netlist simulated with Icarus, 7 tests.
* Public smoke test `evaluator/public_check.py T06 .`: passed.
* Yosys `synth -flatten; check -assert`: no latches, no problems.

Further checks run during development (not part of the default `run.sh`):

* `BENCH_SEED=7 T06_FORMAL=1 ./run.sh`: 78/78 passed.
* `BENCH_SEED=0`, `BENCH_SEED=-5` and `BENCH_SEED=99999999999`: 77/77 passed each
  (a seed outside 1..2^31-1 is hashed into that range for the directed tests).
* Seed sweep with the Verilator binary: all 12 tests × seeds 1–150,
  1000000–1000150, 2147483500–2147483647 at scale 1 and 2000–2060 at scale 8:
  6,120 runs, 0 failures.
* Two consecutive runs with the same seed produce identical per-test results
  and statistics; a copy with a deliberately broken RTL makes `run.sh` exit 1.
* `python3 verif/mutants.py 20260925`: **43 of 43 mutants killed**, including
  the classes named in the task card (AW/W assumed simultaneous, commit in
  SETUP, wrong PSTRB mapping, stalled response overwritten, PSLVERR dropped)
  plus decode, priority, payload-hold and reset-survival bugs. Seven reset
  mutants were also built with 2-state Verilator, where they pass the
  non-reset tests and are caught by `directed_reset` and `random_reset`.
* `verif/formal/run_formal.sh` (SymbiYosys, yices): unbounded proof by
  k-induction **passed**, BMC to depth 60 passed, 4 cover targets reached. The
  harness has unconstrained inputs except the AXI valid-hold rule and proves
  the APB protocol, payload/prot/strobe match against shadow copies of the
  accepted requests, the response mapping, response stability and one-deep
  buffering. Four hand-made mutants make the proof fail. Reset is modelled as
  an initial cycle only; asynchronous behaviour is covered by simulation.

## PPA

I found no standard-cell library, LEF or PDK on this host, so no physical
area, timing or power number could be produced:

```sh
find / -name "*.lib" -size +100k
#   -> nothing
find <EDA tool install dirs> /usr/share /opt -maxdepth 6 \
     \( -name "*.lib" -o -name "*.lib.gz" -o -name "*.lef" -o -name "*.tlef" \)
#   -> only /usr/share/yosys/{cells.lib,coolrunner2/xc2_dff.lib,greenpak4/gp_dff.lib}
#      (flip-flop-only / CPLD libraries)
yosys ... dfflibmap -liberty /usr/share/yosys/cells.lib; abc -liberty /usr/share/yosys/cells.lib
#   -> ABC: 'library has 0 cells (10 skipped: 10 seq)', "Error: Current library is not available"
openroad -version      # 26Q2-1164-g08f67ee5ec, installed but unusable without a platform
```

What was measured instead is a technology-independent proxy, `ppa/run_ppa.sh`
(Yosys 0.69): generic synthesis with enable/sync-reset flop inference disabled
(so every hold mux is a counted gate), mapping to a simple CMOS gate set, the
transistor estimate of Yosys' CMOS cost table, 16T per plain DFF (Yosys figure)
and an **assumed** 20T per async-reset DFF, and the longest topological path
between flops/ports as a depth proxy. These are not silicon numbers.

| Design | FFs | async-reset FFs | plain FFs | comb. gates | comb. transistors | total transistors (est.) | depth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `variant_a_naive` (baseline) | 206 | 206 | 0 | 397 | 3194 | 7314 | 9 |
| `variant_b_full_addr` | 151 | 151 | 0 | 344 | 2576 | 5596 | 9 |
| `variant_c_all_reset` | 117 | 117 | 0 | 312 | 2148 | 4488 | 6 |
| **delivered RTL** | **117** | **19** | **98** | **276** | **2314** | **4262** | **7** |
| `variant_d_wblock` (rejected) | 117 | 19 | 98 | 248 | 2140 | 4088 | 8 |

Optimization steps, each undone in one variant (`ppa/make_variants.py`
generates them from the delivered RTL into `build/ppa/variants/`; they are not
shipped as source files because they carry the same module name as the design;
a, b and c pass the directed tests, `random_mixed` and `random_reset` under
Icarus):

1. **a → b: no dedicated APB output registers.** The request buffers drive the
   bus through a mux; −55 flops, −24 % on the estimate.
2. **b → c: pre-decoded address.** Store `addr[15:2]` plus one "bad" bit
   instead of 32 address bits per buffer; −34 flops, the 18-input decode moves
   in front of the buffer and off the arbitration path; −20 %.
3. **c → delivered: no reset on payload flops.** Same flop count; 98 flops lose
   their reset pin. The proxy credits this only through the assumed 4T
   difference (−5 %); the combinational part is the same logic and its
   difference between the two rows (2148 vs 2314) is mapping noise of the
   generic flow, so this step is the least certain of the three.

Overall the delivered RTL is 43 % fewer flops and about 42 % lower on the
transistor estimate than the naive baseline, with a logic depth of 7 generic
gates.

Rejected: `variant_d_wblock` removes the 32 AND gates on `PWDATA` (−4 %) by
refusing W beats while an APB read is running. It makes W acceptance depend on
read traffic, which weakens the "independent W buffer" behaviour; it fails the
testbench's READY-independence check by construction and was not taken.

## Known limitations

* No physical PPA numbers (see above); the comparison is a gate-level proxy.
* Throughput: request buffers are held for the duration of their transaction
  and there is one idle (arbitration) cycle between APB transfers, so the
  bridge moves at most one transfer per 3 cycles. This was traded for area.
* `RDATA`, `PADDR`, `PPROT` are not reset and are undefined/stale while not
  qualified by `RVALID`/`PSEL`.
* The READY outputs depend combinationally on `rst_n` (one AND gate).
* The interpretation choices listed above (notably DECERR over zero-strobe
  OKAY, READY low in reset, DECERR/zero-strobe requests taking an arbitration
  turn) are not spelled out by the task text; a checker assuming the opposite
  would disagree.
* The formal proof treats reset as an initial state; asynchronous reset
  assertion is verified by simulation only. Clock-domain or metastability
  aspects of `rst_n` release (reset synchronisation) are outside the task and
  not handled inside the bridge.
* The testbench's READY-equals-buffer-occupancy and arbitration-timing checks
  describe this implementation's intended behaviour and are stricter than the
  task text.
