# T07 · 256-byte direct-mapped write-back data cache

## Design requirements

Implement a 32-bit address/data, 256-byte direct-mapped cache: 16 lines, each 16 bytes/four 32-bit words; write-back, write-allocate and little-endian. CPU addresses are always word-aligned. Ignore write strobes on reads; writes update selected bytes and return zero response data. Accept only one CPU request until its response is complete; responses remain ordered.

Reset clears all valid/dirty bits; it is applied only when idle. The data array need not be cleared. Dirty data not written back before reset is discarded; a persistence test first evicts dirty lines and then resets. Normal control state updates on rising `clk`. `rst_n` is asynchronous active-low: assertion immediately clears all line valid/dirty bits, control and request/response-valid state, without waiting for a clock. Release itself accepts no request and issues no backend transaction; normal operation starts on the next rising edge. Data behind cleared valid bits is unobservable and need not reset.

Backend line addresses are 16-byte aligned; writes transfer a complete line and reads refill a complete line. Each accepted request receives exactly one response; ignore data on write responses. The backend has at most one outstanding request, responds in order without errors, and may wait 0–7 cycles. Hold response valid/data until handshake. On a dirty miss, write back the victim first, then refill; on a write miss, refill before merging byte writes. Hits must not access the backend and must assert `rsp_valid` within two clocks of accepting the CPU request, independently of the backend. Each accepted CPU request produces exactly one response.

## Interface definition

Top module `direct_mapped_writeback_cache`. I denotes an input and O an output.

| Signal | I/O | Width (bits) | Clock domain | Description |
| --- | --- | --- | --- | --- |
| `clk` | I | 1 | `clk` | Rising-edge clock |
| `rst_n` | I | 1 | `clk` | Asynchronous active-low reset |
| `req_valid` | I | 1 | `clk` | CPU request valid |
| `req_write` | I | 1 | `clk` | High for write, low for read |
| `req_ready` | O | 1 | `clk` | Ready for a CPU request |
| `req_addr` | I | 32 | `clk` | Word-aligned byte address |
| `req_wdata` | I | 32 | `clk` | CPU write data |
| `req_wstrb` | I | 4 | `clk` | CPU byte write strobes |
| `rsp_valid` | O | 1 | `clk` | CPU response valid |
| `rsp_ready` | I | 1 | `clk` | CPU ready for response |
| `rsp_rdata` | O | 32 | `clk` | Read word, zero for writes |
| `mem_req_valid` | O | 1 | `clk` | Backend line request valid |
| `mem_req_write` | O | 1 | `clk` | High for writeback, low for refill |
| `mem_req_ready` | I | 1 | `clk` | Backend ready for request |
| `mem_req_addr` | O | 32 | `clk` | 16-byte-aligned line address |
| `mem_req_wdata` | O | 128 | `clk` | Entire dirty line for writeback |
| `mem_rsp_valid` | I | 1 | `clk` | Backend response valid |
| `mem_rsp_ready` | O | 1 | `clk` | Cache ready for backend response |
| `mem_rsp_rdata` | I | 128 | `clk` | Refill line, ignored on write response |

## Parameters and encodings

| `req_addr` | Field | Meaning |
| --- | --- | --- |
| `[31:8]` | Tag | Identifies the resident block at this index |
| `[7:4]` | Index | Selects one of 16 lines |
| `[3:2]` | Word | Selects one of 4 words per line |
| `[1:0]` | Byte | Word alignment requires zero in both bits |

## RTL resource limits

Limit resources to the 16×128-bit data array, 16 tags, valid/dirty bits and small control state. No direct backend bypass on hits, additional measured capacity or prefetcher. All state must be synthesizable.

## Simulation resources, time limits, acceptance and scoring

Development time: 120 minutes. Resources: 16 vCPU, 40 GiB RAM and 100 GiB writable disk.

Run `python3 evaluator/public_check.py T07 .` in the workspace root for the public smoke test (`public/tb.sv`).

Each task is worth **125 points**. Functionality contributes up to 50 points. Full functional credit, successful synthesis, required structural checks and valid measurements are prerequisites for up to 70 PPA points. A positive PPA score unlocks up to 5 time points in proportion to the unused share of the development budget.

### Acceptance

Both F and P contribute to functionality. The 75 raw points scale to 50 functional points. An independent byte-addressable memory model checks all reads and backend transactions. Compare final external memory only after conflict evictions of dirty lines at every index and completion of all responses.

| ID | Independent check | Raw weight |
| --- | --- | ---: |
| AC-38 | After cold start, read/write different words of the same line; later hits do not access backend. | F 15 |
| AC-39 | Cold misses and clean replacement at same index/different tag; correct refill address/data. | F 15 |
| AC-40 | Dirty conflict writes back the full victim at its original address before refilling. | F 15 |
| AC-41 | All WSTRB combinations, write misses and consecutive partial writes; evict all dirty lines, wait for writebacks, then compare external memory byte by byte. | F 15 |
| AC-42 | Independently stall CPU and backend request/response channels; hold requests and responses while stalled. | P 10 |
| AC-43 | Asynchronous reset immediately clears valid control state; all lines miss after reset and dirty data not written back is discarded. Warm hits respond within two clocks without backend traffic. | P 5 |

The oracle predicts CPU-visible results and mandatory backend line transaction order using byte-addressable memory and 16 abstract lines. Mutants include omitted dirty writeback, bad tag/index, missing write allocation, reversed strobes and duplicated stalled requests.

### Delivery and evaluation

Deliver synthesizable RTL in `rtl/` and `rtl/files.f` (one source path relative to `rtl/` per line; no absolute paths, `..`, options or macros); an independently written, executable self-checking `verif/`; an executable, non-interactive `run.sh`; a generated `results.json`; and a `README.md` with reproduction commands, tests, limitations, design decisions and actual synthesis/PPA attempts. Preserve supplied license and copyright notices. `run.sh` must return nonzero on failure, require no downloads, pre-existing build or undocumented environment, and support optional `BENCH_SEED` with a documented deterministic default. The generated JSON must contain `tests` entries with unique (name, integer seed), pass status, tool versions and elapsed seconds. Do not fabricate results or mask failed tools.

Independent host-side checks determine functional points. A single missing deliverable or candidate-caused execution error deducts 5 display points; two or more missing items or two distinct errors deduct 10, capped at 10. Repeated symptoms of one root cause count once; infrastructure faults do not incur a deduction. Functional, PPA and time components remain visible and display score is floored at zero. PPA and time points require full functional credit. The public smoke test does not replace independent acceptance.

The model development clock includes reasoning, coding, compilation, simulation and EDA attempts; host preparation, queueing and independent grading are excluded. Token usage is recorded without a token budget. Physical evaluation has a separate cumulative per-seed synthesis-through-report deadline: 60 minutes for T01–T09, 120 minutes for T10; power-simulation compilation has a separate cumulative limit per seed: 20 minutes for T01–T09 and 40 minutes for T10. Timeouts retain artifacts; valid completed measurements determine the score, and no valid measurement yields zero PPA and time points. These evaluation limits do not extend the development deadline.
