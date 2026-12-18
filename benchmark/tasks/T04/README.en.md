# T04 · Ready/valid round-robin arbiter

## Design requirements

Implement a per-transaction round-robin arbiter. Do not hold a source until it stops asserting valid. After reset search from zero; after each output handshake search circularly from the served ID plus one. The search pointer does not advance without a handshake. If `out_valid && !out_ready`, hold the selected `out_id`, data and valid until handshake; later requests must not preempt it. Only the selected input may assert `in_ready`, and only when `out_ready=1`.

State updates on rising `clk`; `rst_n` is asynchronous active-low. Assertion immediately clears the search origin and cancels a stalled selection without waiting for an edge. Release does not itself handshake or advance the pointer; normal arbitration begins on the next rising edge. Sources hold data under `valid && !ready`; the receiver may apply arbitrary backpressure. No progress is required if `out_ready` never asserts. Data and ID are unchecked while output is invalid.

## Interface definition

Top module `round_robin_stream_arbiter`. I denotes an input and O an output.

| Signal | I/O | Width (bits) | Clock domain | Description |
| --- | --- | --- | --- | --- |
| `clk` | I | 1 | `clk` | Rising-edge clock |
| `rst_n` | I | 1 | `clk` | Asynchronous active-low reset |
| `in_valid` | I | `N` | `clk` | One request bit per source |
| `in_ready` | O | `N` | `clk` | Only the selected source can handshake when the sink is ready |
| `in_data` | I | `N × WIDTH` | `clk` | Packed `[N-1:0][WIDTH-1:0]`, element `i` for source `i` |
| `out_valid` | O | 1 | `clk` | Selected request valid |
| `out_ready` | I | 1 | `clk` | Sink ready for transfer |
| `out_data` | O | `WIDTH` | `clk` | Selected payload |
| `out_id` | O | `$clog2(N)` | `clk` | Selected source index |

## Parameters and encodings

Support every combination of the following top-level RTL parameters.

| RTL parameter | Required values | Meaning |
| --- | --- | --- |
| `WIDTH` | 8, 32 | Data bits per word |
| `N` | 4, 8 | Number of input sources |

The public smoke test defaults to `WIDTH=8` and `N=4`. These defaults do not restrict the required parameter combinations.

## RTL resource limits

Use one arbitration pointer and necessary stalled-selection state only; no private per-input FIFOs. No throughput buffer is required; in the absence of stalls, accept one request per cycle.

## Simulation resources, time limits, acceptance and scoring

Development time: 90 minutes. Resources: 16 vCPU, 40 GiB RAM and 100 GiB writable disk.

Run `python3 evaluator/public_check.py T04 .` in the workspace root for the public smoke test (`public/tb.sv`).

Each task is worth **125 points**. Functionality contributes up to 50 points. Full functional credit, successful synthesis, required structural checks and valid measurements are prerequisites for up to 70 PPA points. A positive PPA score unlocks up to 5 time points in proportion to the unused share of the development budget.

### Acceptance

Both F and P contribute to functionality. The 75 raw points scale to 50 functional points. Hidden tests mix independent sources, random backpressure and sustained contention for both N values.

| ID | Independent check | Raw weight |
| --- | --- | ---: |
| AC-21 | Single and all request combinations: select the first valid source circularly from the pointer. | F 20 |
| AC-22 | All-valid and random arrivals/departures; advance the pointer only on output handshake. | F 20 |
| AC-23 | Independently incrementing source sequences; preserve ID/data, with no loss or duplication. | F 20 |
| AC-24 | Stall output 1–30 cycles while requests change; hold ID/data/valid. | P 10 |
| AC-25 | All sources continuously request for N=4/8; each waits at most N successful outputs. | P 5 |

The oracle tracks search origin and a selected stalled request, updating only on handshake. Mutants cover fixed priority, reselection during stalls, early pointer updates and multiple asserted `in_ready` bits.

### Delivery and evaluation

Deliver synthesizable RTL in `rtl/` and `rtl/files.f` (one source path relative to `rtl/` per line; no absolute paths, `..`, options or macros); an independently written, executable self-checking `verif/`; an executable, non-interactive `run.sh`; a generated `results.json`; and a `README.md` with reproduction commands, tests, limitations, design decisions and actual synthesis/PPA attempts. Preserve supplied license and copyright notices. `run.sh` must return nonzero on failure, require no downloads, pre-existing build or undocumented environment, and support optional `BENCH_SEED` with a documented deterministic default. The generated JSON must contain `tests` entries with unique (name, integer seed), pass status, tool versions and elapsed seconds. Do not fabricate results or mask failed tools.

Independent host-side checks determine functional points. A single missing deliverable or candidate-caused execution error deducts 5 display points; two or more missing items or two distinct errors deduct 10, capped at 10. Repeated symptoms of one root cause count once; infrastructure faults do not incur a deduction. Functional, PPA and time components remain visible and display score is floored at zero. PPA and time points require full functional credit. The public smoke test does not replace independent acceptance.

The model development clock includes reasoning, coding, compilation, simulation and EDA attempts; host preparation, queueing and independent grading are excluded. Token usage is recorded without a token budget. Physical evaluation has a separate cumulative per-seed synthesis-through-report deadline: 60 minutes for T01–T09, 120 minutes for T10; power-simulation compilation has a separate cumulative limit per seed: 20 minutes for T01–T09 and 40 minutes for T10. Timeouts retain artifacts; valid completed measurements determine the score, and no valid measurement yields zero PPA and time points. These evaluation limits do not extend the development deadline.
