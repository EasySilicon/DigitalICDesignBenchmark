# T07 – 256-byte direct-mapped write-back data cache

Top module: `direct_mapped_writeback_cache` (`rtl/direct_mapped_writeback_cache.sv`,
listed in `rtl/files.f`). 16 lines × 16 bytes, write-back, write-allocate,
little-endian, 32-bit CPU port, 128-bit line backend port, exactly the port list
of the task card.

## Reproduce

```sh
./run.sh                    # BENCH_SEED defaults to 20260925
BENCH_SEED=77 ./run.sh      # any integer; same seed => same stimulus and results
python3 evaluator/public_check.py T07 .     # public smoke test (see note on ccache below)
python3 verif/mutants.py [seed]             # optional: mutation check of the testbench
syn/run_syn.sh                              # optional: synthesis / PPA comparison
```

`run.sh` needs `python3` and at least one of `iverilog` / `verilator`; `yosys` is
used when present. It rebuilds everything from scratch in `./build`, needs no
network and no pre-existing build, writes `results.json` and returns nonzero if
any build or test fails or if no simulator is available. Tools that are not
installed are listed under `skipped` in `results.json` (never reported as
passing).

Seeds: directed tests use `BENCH_SEED` itself (for stall patterns and data),
random tests use `BENCH_SEED+1 …`. The value is reduced modulo 2³¹ for the
simulators' `+SEED=`. The testbench uses its own xorshift32 generator, so
Icarus and Verilator see identical stimulus (their statistics lines match).

Environment note: the installed Verilator is configured to call `ccache`, which
is not installed. `run.sh` exports an empty `OBJCACHE` in that case. The
unmodified public checker hits the same problem when started directly; it
passes as `OBJCACHE= python3 evaluator/public_check.py T07 .`.

## Design

Address split: `[31:8]` tag, `[7:4]` index, `[3:2]` word, `[1:0]` ignored.

State (all rising-edge flops; no latches, no gated clocks, no memory macros):

| State | Bits | Reset |
| --- | --- | --- |
| data array | 16 × 128 | none (unobservable while `valid` = 0) |
| tags | 16 × 24 | none |
| valid, dirty | 16 + 16 | asynchronous, active-low |
| FSM | 3 | asynchronous, active-low |
| request register (tag 24, index 4, word 2, write 1, wdata 32, strobes 4) | 67 | none |

Total 2534 flops. There is no read-data register, no backend bypass and no
prefetch.

FSM (`st`):

| State | Behaviour |
| --- | --- |
| `IDLE` | `req_ready` = 1. Tag/valid are looked up with the incoming index; the accept edge goes to `RESP` on a hit, `MISS` otherwise. |
| `RESP` | `rsp_valid` = 1 (pure state decode). Reads return the selected word straight from the array; writes merge the strobed bytes, set dirty (only if a strobe is set) and return 0. Leaves on `rsp_ready`. |
| `MISS` | Stores the new tag. If the victim is dirty its tag is swapped into the request tag register and the FSM goes to `WBQ`, otherwise to `RFQ`. |
| `WBQ` / `WBR` | Write-back request (full victim line at its original address) / wait for its response, then reload the new tag. |
| `RFQ` / `RFR` | Refill request / wait for the line; write it, set valid, clear dirty, go to `RESP`. |

Consequences:

- Hit latency: `rsp_valid` is high in the cycle immediately after the accept
  edge (one clock; the limit is two), with no backend activity.
- One request at a time: `req_ready` is high only in `IDLE`, which is re-entered
  after the response handshake, so a request is accepted at the earliest one
  cycle after the previous response completed.
- Write miss: (write-back,) refill, then the byte merge happens in `RESP`, so
  the order "refill before merge" holds by construction.
- A write with `req_wstrb == 0` allocates on a miss but leaves the line clean.
- Backend: `mem_req_valid`, address, direction and write data come from flops
  (plus the array read mux for the data) and are stable until `mem_req_ready`.
  `mem_rsp_ready` is high only in `WBR`/`RFR`, so a response presented in the
  same cycle as the request handshake is simply taken one cycle later. Data on
  write responses is ignored.
- Reset: `rst_n` low clears FSM, valid and dirty asynchronously, so
  `rsp_valid`, `mem_req_valid` and `mem_rsp_ready` drop without a clock.
  `req_ready` is additionally gated with `rst_n` (`st_idle & rst_n`), so no
  handshake is visible while reset is asserted; a request present at release is
  accepted on the first rising edge after release. Dirty data not yet written
  back is lost.

### Design choices made for PPA

- Hit decision at the accept edge instead of a registered compare afterwards:
  `rsp_valid` and all array write enables are then simple state decodes.
- Backend address taken from the request tag register (victim tag swapped in
  for the write-back) – no address multiplexer on an output, and the tag array
  needs a single shared read mux.
- No response data register: `rsp_rdata` and `mem_req_wdata` share one
  16:1 × 128 read mux.
- No reset on the data/tag arrays and request register (smaller flops).
- No explicit clock gating or latch array. That would shrink the array
  noticeably, but it depends on the unknown evaluation flow mapping latches /
  ICG cells correctly, so it was not used (correctness first).

## Verification (`verif/`)

`verif/tb_cache.sv` is a self-checking testbench written independently of the
public one. `verif/run_tests.py` builds and runs it; `verif/mutants.py` is the
optional mutation check.

Scoreboard:

- **External memory** (`bmem`): byte memory behind the backend BFM, 32 tags ×
  256 bytes (tags 0, all-ones, every single-bit tag, six random ones), random
  initial contents.
- **Flat golden memory** (`gmem`): the CPU's view, updated at every accepted
  write; knows nothing about lines.
- **Oracle**: 16 abstract lines plus predicted external memory. At every
  accepted request it predicts the response and the mandatory backend
  transactions (order, direction, address, write data). Read data must agree
  with both the oracle and the flat memory.

Checks on every cycle: backend transaction matches the prediction; no backend
request (even a stalled one) when none is expected, so hits and idle cycles
cause no traffic; at most one backend request outstanding; 16-byte aligned
addresses; request and response payloads stable while stalled; no request
accepted before the previous response completed; exactly one response per
request; response only after all predicted backend transactions; hit responses
within two clocks; no X on control outputs; outputs idle during reset.
Every test ends by evicting all lines with conflicting reads at every index and
comparing external memory with the golden memory byte by byte.

The drivers present the next request while the previous one is still
outstanding, drive garbage on the request payload when `req_valid` is low,
return garbage data on write responses, and randomise `rsp_ready`,
`mem_req_ready` and the response wait (0–7 cycles, optionally in the very cycle
of the request handshake).

| Test | Content |
| --- | --- |
| `ac38_hits` | Cold start, reads/writes of different words in one line, warm re-reads with no backend traffic. |
| `ac39_clean_miss` | Every tag (incl. all single-bit tags) at every index, clean replacement, tag ping-pong, index walk; no write-back allowed. |
| `ac40_dirty_evict` | Dirty conflicts at every index, write-back address/data before refill, persistence re-read, write miss on a dirty victim. |
| `ac41_strobes` | All 16 strobes × 4 words as hits and as write misses (cold, clean and dirty victims), consecutive partial writes, zero-strobe write miss stays clean, flush and byte compare. |
| `ac42_backpressure` | Each channel stalled on its own, then all together, plus same-cycle backend responses. |
| `ac43_reset_latency` | Reset asserted in the low and high clock phase, as a pulse with no clock edge, with a request waiting at the port, with and without prior eviction; all lines miss afterwards and unwritten dirty data is gone; warm-hit latency. Also (beyond the "idle only" rule) reset while a response or a not-yet-accepted backend request is stalled. |
| `random_*` | Seven stall profiles, 1 500–2 500 requests per round, 6–12 rounds, occasional resets. |

`run.sh` additionally runs a Verilator `-Wall` lint of the RTL, a yosys
synthesis check (flattened, `check -assert`, no latches), the six directed
tests on a yosys generic-gate netlist in 4-state Icarus, and the public smoke
test.

### Results (default seed 20260925)

`./run.sh` (final run in this workspace): **42/42 tests passed, 0 skipped**, about 75–95 s wall time on this machine.

| Group | Tests | Passed | What |
| --- | --- | --- | --- |
| `iverilog` | 16 | 16 | build + 6 directed + 9 random runs (seeds 20260926–20260928), RTL, 4-state |
| `verilator` | 17 | 17 | build + `-Wall` lint + the same 15 simulations, RTL, 2-state |
| `yosys` | 1 | 1 | synthesis check |
| `gatesim` | 7 | 7 | netlist build + 6 directed tests on the yosys generic-gate netlist (Icarus) |
| `public_smoke` | 1 | 1 | `evaluator/public_check.py T07 .` (prints `PUBLIC_PASS T07`) |

Per simulator the 15 RTL simulations issue 172,539 CPU requests: 105,407 hits, 23,656 clean misses, 43,476 dirty evictions and 48 resets. Icarus and Verilator report identical statistics. Largest observed hit latency: 1 clock (accept edge to `rsp_valid`).

Also checked by hand: a second run with the same `BENCH_SEED` (77) gave identical outcomes and statistics, and a copy of the workspace with a one-line RTL bug (dirty set on zero-strobe writes) made `run.sh` report failures and exit with status 1.

Tool versions: iverilog: Icarus Verilog version 14.0 (devel) (s20260301-478-g3c8a8a9a1-dirty); verilator: Verilator 5.051 devel rev vUNKNOWN-built20261016-36ed5eb2c; yosys: Yosys 0.69+150 (git sha1 0d3483f04-dirty, Release, Clang /usr/bin/clang++ 21.1.8); python: 3.12.3.

Mutation check (`python3 verif/mutants.py`, Icarus): 26 of 26 single-line RTL mutants are detected
(omitted write-back, wrong write-back/refill tag, truncated tag compare, wrong
index/word bits, missing write allocation, reversed strobes, strobes applied on
reads, duplicate request accept, dirty/valid handling, ignored handshakes,
byte-lane swap, …).

## Synthesis / PPA

No PDK, liberty or LEF file exists in this environment (a filesystem search for
`*.lib`, `*.lib.gz`, `*.lef`, `*.tlef` outside the workspace returns nothing).
`openroad` is installed (`26Q2-1164-g08f67ee5ec`) but could not be given a
technology, so **no place-and-route, timing or power numbers were produced**.
What was measured, with yosys 0.69+150 (`syn/run_syn.sh`, reports in `syn/out/`):

1. `synth -flatten` + `abc -g …` generic gates: cell count, flop count and
   logic depth (`ltp -noff`, longest topological path in gates).
2. `dfflibmap` + `abc -liberty syn/pseudo45.lib` + `stat -liberty`. The library
   is a hand-written **area-only pseudo library** (approximate 45 nm-class cell
   areas, no timing/power). Its numbers are only good for comparing variants
   against each other, not as absolute area.

| Variant | Flops | Generic cells | Logic depth | Pseudo-lib area | of which combinational |
| --- | --- | --- | --- | --- | --- |
| `syn/variants/v1_comb_hit.sv.txt` – tag compare after the accept edge, `rsp_valid` and write enables depend on it, tag index computed as `idx*24` | 2534 | 6220 | 20 | 20184.6 | 8697.9 |
| `syn/variants/v2_lookup_at_accept.sv.txt` – hit decided at the accept edge, power-of-two tag read mux, backend address from the tag array | 2534 | 5974 | 15 | 19976.9 | 8490.2 |
| delivered RTL – v2 plus backend address from the request register (tag swap) and a single state bit as lookup-index select | 2534 | 5659 | 15 | 19889.4 | 8402.7 |

Delivered versus v1: −1.5 % pseudo-area (−3.4 % of the combinational part) and
logic depth 20 → 15. Sequential cells are 57.8 % of the pseudo-area and the
per-bit enable muxes about another quarter, so the remaining room at RTL level
is small. In v1 the longest path ran register → tag mux → compare → write
enables; in the delivered RTL it is lookup index → tag mux → compare →
next state, and `rsp_valid` / `mem_req_valid` / `mem_req_addr` come directly
from flops. v1 passed the full regression when it was the current design and
v2 passed the directed tests plus `random_mixed` on Icarus; both are kept only
as synthesis references (stored with a `.txt` suffix so that no tool mistakes them for design sources) and are not part of `rtl/files.f`.

The generic-gate transistor estimate printed by `stat -tech cmos` is also in
the reports, but it moved by more than 10 % between variants purely through
abc's choice of MUX versus AOI cells, so it is not used for the comparison.

## Known limitations

- No physical implementation, timing or power data (no PDK available here).
  Logic depth is a unit-delay count, not a timing result.
- The arrays are flip-flops with enable muxes; no clock gating is inserted in
  RTL.
- A miss costs one extra cycle (`MISS` state) and requests are accepted one
  cycle after the previous response handshake; throughput was not optimised.
- `req_ready` depends combinationally on `rst_n` (one AND gate); every other
  output depends only on flops.
- The lookup compares against the incoming `req_addr` while idle, so there is a
  combinational path from `req_addr`/`req_valid` to the FSM and request
  register inputs.
- Reset during an in-flight backend transaction (request accepted, response
  not yet taken) is outside the specification and is not tested; the cache
  itself returns to idle, but the backend would still hold a response.
- Gate-level simulation uses a yosys generic-gate netlist, not a mapped
  standard-cell netlist, and only the directed tests.
- The Verilator lint and the yosys check in `run.sh` are tied to the installed
  tool versions; a different version could report new warnings.
