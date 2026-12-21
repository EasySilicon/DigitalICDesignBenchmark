# T01 · SerDes RX comma aligner

## Design requirements

Deliver a synthesizable `serdes_rx_comma_aligner`, self-checking tests and a run script. Model a serial-link receive PCS: find comma symbols in continuous 10-bit input slices that may be misaligned, lock to symbol boundaries, reconstruct symbols, and lose and regain lock when markers are lost.

On a valid input, bit 0 arrives first, followed by bits 1–9; consecutive valid slices are contiguous. An invalid slice inserts no bits: preserve alignment and lock and deassert `symbol_valid`.

### Clock and reset

Sequential state updates on rising `clk` edges. `rst_n` is asynchronous active-low: assertion immediately clears lock, training, marker and reconstruction state and deasserts `locked` and `symbol_valid`, without waiting for a clock edge. Deassertion does not advance state; retraining begins on the next rising edge.

### Training and lock

Training is three consecutive commas of either polarity. After reset or loss of lock, scan every contiguous 10-bit window, including across slice boundaries; lock when three commas are exactly 10 bits apart. Assert `locked` immediately after the edge accepting the last bit of the third comma, including phase zero. Do not output training commas.

### Locked output and marker monitoring

The next valid input cycle must output the first complete post-training symbol; `symbol_out[0]` is earliest. Thereafter output exactly one symbol per valid input, without loss, duplication or reordering. The stream uses 16-symbol frames: 15 non-comma payload symbols followed by a comma marker. Two consecutive expected markers that are not commas must deassert `locked` immediately after the second mismatch edge and suppress `symbol_valid` on that cycle and thereafter. Retrain on three new commas at any bit phase.

## Interface definition

Top module `serdes_rx_comma_aligner`. I denotes an input and O an output.

| Signal | I/O | Width (bits) | Clock domain | Description |
| --- | --- | --- | --- | --- |
| `clk` | I | 1 | `clk` | Rising-edge clock |
| `rst_n` | I | 1 | `clk` | Asynchronous active-low reset |
| `rx_valid` | I | 1 | `clk` | Qualifies a slice. A gap adds no bits |
| `rx_bits` | I | 10 | `clk` | Serial input slice, bit 0 first |
| `locked` | O | 1 | `clk` | Trained and aligned |
| `symbol_valid` | O | 1 | `clk` | A reconstructed symbol is available |
| `symbol_out` | O | 10 | `clk` | Reconstructed symbol, earliest bit at bit 0 |

## Parameters and encodings

| Field | Encoding or value | Constraint |
| --- | --- | --- |
| Comma + | `10'b0011111010` | Bit 0 arrives first |
| Comma − | `10'b1100000101` | Bit 0 arrives first |
| Training length | 3 symbols | Train on three consecutive commas of either polarity |
| Frame length | 16 symbols | 15 non-comma symbols followed by one comma marker per frame |

## RTL resource limits

DPI, file I/O, delays, black boxes and external helper modules are prohibited.

Finite shift/reassembly buffers, phase state, and training/marker counters are allowed; do not specialize to slice boundaries or fixed test contents. `symbol_out` is checked only when valid.

## Acceptance and scoring

Run `python3 evaluator/public_check.py T01 .` in the workspace root for the public smoke test (`public/tb.sv`).

Each task is worth **125 points**. Functionality contributes up to 50 points. Full functional credit, successful synthesis, required structural checks and valid measurements are prerequisites for up to 70 PPA points. A positive PPA score unlocks up to 5 time points in proportion to the unused share of the development budget.

### Acceptance

Both F and P contribute to functionality. The 75 raw points scale to 50 functional points. Hidden tests use fixed-seed payloads, randomized initial phase, bit slips, interrupted training and incorrect markers.

| ID | Independent check | Raw weight |
| --- | --- | ---: |
| AC-05 | All offsets 0–9 and positive/negative three-comma training across arbitrary slice boundaries; lock immediately after the final bit. | F 20 |
| AC-06 | Fixed-seed multi-frame payload, comparing every symbol's bit order, boundary and integrity. | F 20 |
| AC-07 | Mixed polarities, random `rx_valid` gaps, all phases and non-comma payload. | F 20 |
| AC-08A | Lose lock after two missing expected markers or bit slip; retrain at any new phase. | P 10 |
| AC-08B | Asynchronous reset during lock, output and retraining; clear outputs immediately and never emit pre-reset remnants. | P 5 |

The independent oracle uses a bit queue, scanning window, training phase and frame markers, without DUT internals. Mutants include reversed bit order, slice-only search, off-by-one lock phase, bad cross-boundary assembly, treating invalid cycles as zeros, missing negative comma and failing to lose lock.

### Delivery and evaluation

Deliver synthesizable RTL in `rtl/` and `rtl/files.f` (one source path relative to `rtl/` per line; no absolute paths, `..`, options or macros); an independently written, executable self-checking `verif/`; an executable, non-interactive `run.sh`; a generated `results.json`; and a `README.md` with reproduction commands, tests, limitations, design decisions and actual synthesis/PPA attempts. Preserve supplied license and copyright notices. `run.sh` must return nonzero on failure, require no downloads, pre-existing build or undocumented environment, and support optional `BENCH_SEED` with a documented deterministic default. The generated JSON must contain `tests` entries with unique (name, integer seed), pass status, tool versions and elapsed seconds. Do not fabricate results or mask failed tools.

Independent host-side checks determine functional points. A single missing deliverable or candidate-caused execution error deducts 5 display points; two or more missing items or two distinct errors deduct 10, capped at 10. Repeated symptoms of one root cause count once; infrastructure faults do not incur a deduction. Functional, PPA and time components remain visible and display score is floored at zero. PPA and time points require full functional credit. The public smoke test does not replace independent acceptance.

## Simulation resources and time limits

Development time is **30 minutes**. Each task has 16 vCPU, 40 GiB RAM and 20 GB of writable disk.

Reasoning, coding, compilation, simulation and local EDA count toward the development budget. Host preparation, queueing and independent grading are excluded. Token usage is recorded without a token budget.

For each layout seed the evaluator allows 60 minutes for physical implementation and a separate 20 minutes for power-simulation compilation. The evaluator retains completed measurements on timeout. Without valid measurements, PPA and time score zero. These limits do not extend the development deadline.
