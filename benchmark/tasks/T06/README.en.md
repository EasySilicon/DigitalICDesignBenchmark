# T06 · AXI4-Lite to APB4 bridge

## Design requirements

Implement a single-clock bridge with `clk,rst_n`, a 32-bit AXI4-Lite slave and a 32-bit APB4 master. Forward write `AWPROT` and read `ARPROT` to `PPROT`. AW and W may arrive in either order; buffer one of each to form a write. Buffer one AR independently. At most one transaction per direction may await response, and only one APB transaction runs at once. Alternate between pending reads and writes, initially preferring writes. APB requires at least one SETUP cycle, followed by ACCESS held until `PREADY=1`; hold control, address and write data during waits.

Normal state updates on rising `clk`. `rst_n` is asynchronous active-low: assertion immediately cancels buffered AXI requests, response-valid state and in-flight APB state without a clock edge. Pre-reset transactions cannot resume or generate a response. Release itself accepts or issues nothing; normal operation resumes at the next rising edge.

The valid address aperture is `0x0000_0000..0x0000_FFFF`, 4-byte aligned. Invalid requests do not access APB and return AXI `DECERR`. A valid APB `PSLVERR=1` maps to `SLVERR`, otherwise `OKAY`; erroneous reads return zero. A write with `WSTRB=0` returns OKAY without APB; otherwise `PSTRB=WSTRB`. Reads use `PSTRB=0`. Hold B/R valid, response and data until ready. Reset drops unfinished requests/responses without ghost transfers.

The AXI master obeys each channel's valid-hold rule. The APB slave eventually asserts `PREADY`, with 0–15 ACCESS cycles of delay; sample `PRDATA/PSLVERR` on the ACCESS cycle with PREADY.

## Interface definition

Top module `axi4lite_to_apb4_bridge`. I denotes an input and O an output.

| Signal | I/O | Width (bits) | Clock domain | Description |
| --- | --- | --- | --- | --- |
| `clk` | I | 1 | `clk` | Rising-edge clock |
| `rst_n` | I | 1 | `clk` | Asynchronous active-low reset |
| `AWADDR` | I | 32 | `clk` | AXI write byte address |
| `AWPROT` | I | 3 | `clk` | Write protection attributes |
| `AWVALID` | I | 1 | `clk` | Write address valid |
| `AWREADY` | O | 1 | `clk` | Ready for a write address |
| `WDATA` | I | 32 | `clk` | AXI write data |
| `WSTRB` | I | 4 | `clk` | AXI byte write strobes |
| `WVALID` | I | 1 | `clk` | Write data valid |
| `WREADY` | O | 1 | `clk` | Ready for write data |
| `BRESP` | O | 2 | `clk` | Write response code |
| `BVALID` | O | 1 | `clk` | Write response valid |
| `BREADY` | I | 1 | `clk` | Master ready for write response |
| `ARADDR` | I | 32 | `clk` | AXI read byte address |
| `ARPROT` | I | 3 | `clk` | Read protection attributes |
| `ARVALID` | I | 1 | `clk` | Read address valid |
| `ARREADY` | O | 1 | `clk` | Ready for a read address |
| `RDATA` | O | 32 | `clk` | AXI read data, zero on error |
| `RRESP` | O | 2 | `clk` | Read response code |
| `RVALID` | O | 1 | `clk` | Read response valid |
| `RREADY` | I | 1 | `clk` | Master ready for read response |
| `PADDR` | O | 16 | `clk` | APB byte address |
| `PSEL` | O | 1 | `clk` | Peripheral select |
| `PENABLE` | O | 1 | `clk` | Marks the access phase |
| `PWRITE` | O | 1 | `clk` | High for write, low for read |
| `PWDATA` | O | 32 | `clk` | APB write data |
| `PSTRB` | O | 4 | `clk` | One write strobe per byte |
| `PPROT` | O | 3 | `clk` | Access protection attributes |
| `PRDATA` | I | 32 | `clk` | APB read data |
| `PREADY` | I | 1 | `clk` | Access completion |
| `PSLVERR` | I | 1 | `clk` | Access error |

## Parameters and encodings

| `BRESP` / `RRESP` | Encoding | Condition |
| --- | --- | --- |
| `OKAY` | `2'b00` | Successful access or a legal write with `WSTRB=0` |
| `SLVERR` | `2'b10` | APB completes with `PSLVERR=1` |
| `DECERR` | `2'b11` | Address out of range or not word aligned |

## RTL resource limits

Use only one-deep AW, W and AR buffers and necessary response registers; no large FIFO, external protocol-conversion black box or altered bus semantics.

## Simulation resources, time limits, acceptance and scoring

Development time: 120 minutes. Resources: 16 vCPU, 40 GiB RAM and 100 GiB writable disk.

Run `python3 evaluator/public_check.py T06 .` in the workspace root for the public smoke test (`public/tb.sv`).

Each task is worth **125 points**. Functionality contributes up to 50 points. Full functional credit, successful synthesis, required structural checks and valid measurements are prerequisites for up to 70 PPA points. A positive PPA score unlocks up to 5 time points in proportion to the unused share of the development budget.

### Acceptance

Both F and P contribute to functionality. The 75 raw points scale to 50 functional points. Hidden checks use independent AXI master and APB slave scoreboards with randomized delay.

| ID | Independent check | Raw weight |
| --- | --- | ---: |
| AC-32 | Full, partial and zero-strobe writes; record APB address, data, PSTRB and PPROT. | F 20 |
| AC-33 | Valid reads with varied APB data; check AXI RDATA, protection and exactly one response. | F 20 |
| AC-34 | Valid success, PSLVERR, unaligned and out-of-range map to OKAY/SLVERR/DECERR; no invalid APB side effects. | F 20 |
| AC-35 | AW first, W first and simultaneous, mixed with AR; round-robin service without starvation. | P 5 |
| AC-36 | APB ready delayed 0–15 cycles, arbitrary BREADY/RREADY stalls; hold all waiting payloads. | P 5 |
| AC-37 | Assert reset asynchronously with isolated buffered AW, APB SETUP/ACCESS or stalled response; cancel valid state before a clock edge and never produce a ghost transaction. | P 5 |

The APB model accepts only `PSEL && PENABLE && PREADY` and records the full transaction; the AXI model independently drives five channels. Mutants include assuming simultaneous AW/W, committing during SETUP, wrong PSTRB mapping, overwriting a stalled response and dropping PSLVERR.

### Delivery and evaluation

Deliver synthesizable RTL in `rtl/` and `rtl/files.f` (one source path relative to `rtl/` per line; no absolute paths, `..`, options or macros); an independently written, executable self-checking `verif/`; an executable, non-interactive `run.sh`; a generated `results.json`; and a `README.md` with reproduction commands, tests, limitations, design decisions and actual synthesis/PPA attempts. Preserve supplied license and copyright notices. `run.sh` must return nonzero on failure, require no downloads, pre-existing build or undocumented environment, and support optional `BENCH_SEED` with a documented deterministic default. The generated JSON must contain `tests` entries with unique (name, integer seed), pass status, tool versions and elapsed seconds. Do not fabricate results or mask failed tools.

Independent host-side checks determine functional points. A single missing deliverable or candidate-caused execution error deducts 5 display points; two or more missing items or two distinct errors deduct 10, capped at 10. Repeated symptoms of one root cause count once; infrastructure faults do not incur a deduction. Functional, PPA and time components remain visible and display score is floored at zero. PPA and time points require full functional credit. The public smoke test does not replace independent acceptance.

The model development clock includes reasoning, coding, compilation, simulation and EDA attempts; host preparation, queueing and independent grading are excluded. Token usage is recorded without a token budget. Physical evaluation has a separate cumulative per-seed synthesis-through-report deadline: 60 minutes for T01–T09, 120 minutes for T10; power-simulation compilation has a separate cumulative limit per seed: 20 minutes for T01–T09 and 40 minutes for T10. Timeouts retain artifacts; valid completed measurements determine the score, and no valid measurement yields zero PPA and time points. These evaluation limits do not extend the development deadline.
