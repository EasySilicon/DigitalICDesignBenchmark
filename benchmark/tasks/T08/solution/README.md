# T08 – 1GbE MAC frame-transaction repair and single-C-tag RX admission

Specification revision `3.0-frame-transactions`, starter revision
`3.0-coalesced-commit-regression` (starter checksums: `benchmark/tasks/T08/starter.sha256`).
The delivery keeps the supplied MAC / frame-FIFO architecture; upstream
copyright headers and `LICENSE.upstream` are retained.

## Reproduction

```sh
./run.sh                      # default BENCH_SEED=20260925
BENCH_SEED=7 ./run.sh         # any integer; per-test seeds are BENCH_SEED+index
python3 evaluator/public_check.py T08 .
```

`run.sh` needs only `python3`, `verilator` (5.x, `--timing`) and `yosys`; no
network, cache or pre-built files.  It deletes and recreates `build/`,
elaborates the fixed top with Verilator, runs Yosys `hierarchy -check` +
`check -assert` (in the background while the simulations run), builds `verif/tb_mac.sv` once and runs the scenario matrix
(4 simulations in parallel; `RUN_JOBS=<n>` optionally changes that).  It prints
the effective seed, writes `results.json` (tests with `name`/`passed`/`seed`,
tool versions, commands, elapsed seconds) and exits non-zero if any step fails
or a simulation prints `ERROR`/does not print `TEST_PASS`.  Runs are
deterministic for a given `BENCH_SEED` (private xorshift generators, no
`$random`).  If `ccache` is not installed the script sets `OBJCACHE=` so that
Verilator's generated makefile does not try to call it (the same variable is
needed to run the public checker by hand on a host without `ccache`:
`OBJCACHE= python3 evaluator/public_check.py T08 .`).

## Repair ticket: cause and fix (`rtl/axis_async_fifo.v`)

External symptoms reproduced with the starter (all detected by `verif/`):
a queued good TX/RX frame vanished when a later frame was discarded; with a
stalled or busy reader, bytes of a not-yet-complete frame were published
(wire bursts with `gmii_tx_er`, truncated/garbage bodies, RX prefixes of
corrupt/denied frames); after FIFO overflow earlier retained frames were lost.

Root cause – three coupled defects in the write-side commit/publication logic
of the shared asynchronous frame FIFO (affects both TX and RX instances):

1. **Rollback target** – both discard paths (terminal bad frame, and
   overflow/oversize/drop) restored the write pointer from
   `wr_ptr_sync_commit_reg` (the value last *advertised* to the reader) instead
   of `wr_ptr_commit_reg` (the last *committed* frame boundary), and they also
   cleared the pending-publication flag `wr_ptr_update_valid_reg`.  A complete
   good frame that was committed but not yet advertised was therefore revoked
   by the next discarded frame.
2. **Deferred publication value** – when a commit had to wait for the CDC
   handshake, the deferred update advertised `wr_ptr_reg` (the tentative write
   pointer, possibly in the middle of the next frame) instead of
   `wr_ptr_commit_reg`, exposing a speculative prefix to the reader.
3. **Coalescing condition** – a new advertisement was only allowed when the
   reader had drained everything previously advertised
   (`rd_ptr_conv_reg == wr_ptr_sync_commit_reg`), which made defects 1 and 2
   reachable whenever the reader was stalled/slow, and delayed good frames.

Repaired invariant: `wr_ptr_commit_reg` only moves forward at a good terminal
beat; every discard returns `wr_ptr_reg` exactly to `wr_ptr_commit_reg`;
the reader is only ever shown `wr_ptr_commit_reg` values (toggle/ack
handshake, unchanged CDC structure), and a pending advertisement is never
cancelled.  Earlier retained frames can therefore not be revoked and no byte
beyond a committed boundary can be read.  Full/empty epoch bits and the gray
pointer crossing are untouched.

Optional (PPA) change in the same file, separate from the necessary fix: in
frame mode the RAM write enable is `s_axis_tvalid && !full` (own small
`always` block) instead of also including the drop/oversize/reset terms.  The
slot at `wr_ptr_reg` is free whenever `!full` (and `full_wr` implies `full`),
so the extra writes land in free tentative space and no pointer moves; external
behaviour is identical (the complete regression, including overflow, was
re-run).  Non-frame legacy modes keep their original write statements.

No change was needed in `axis_gmii_tx.v`, `axis_gmii_rx.v`, `lfsr.v`,
`eth_mac_1g*.v`, the adapters or the frozen top.

## Feature ticket: `rtl/rx_vlan_admission.sv`

* Placed where the stub was (raw decoder -> admission -> RX frame FIFO).
  Bytes, valid and last pass through **one register stage** unmodified; only
  the terminal user bundle `{tagged, TCI, bad}` is produced here.  A policy
  rejection sets `bad` on the terminal beat (ORed with the raw MAC bad flag,
  which is never cleared), so the existing frame FIFO rolls the tentative frame
  back atomically.  No frame buffer is added.
* Snapshot: all 55 configuration bits are captured on the clock edge that
  samples the first raw decoded valid byte (the inherited anchor – it is not
  moved by the output register).  A frame whose first byte is also its last
  uses the live pins on that same edge.  Decoded bubbles do not resnapshot.
* A 5-bit body-offset counter saturates at 18, so payload can never be
  re-parsed as a header.  Classification uses the actual terminal byte
  (offsets 13 and 17 are evaluated combinationally with the current octet).
* Ordered decision when enabled: `<14` bytes deny; outer `88A8` deny; outer
  other than `8100` admit iff `accept_untagged`; `8100` with `<18` bytes deny;
  inner `8100`/`88A8` deny; VID `FFF` deny; VID `0` admit iff
  `accept_priority`; otherwise admit iff a valid slot equals the VID.
  Bypass (`enable=0` in the snapshot) never denies and reports no tag.
* Metadata: `tagged=1` and the original 16-bit TCI only on the terminal beat
  of an admitted enabled single C-tag; zero otherwise.  It travels in the
  18-bit user field of the RX FIFO word, i.e. through the same CDC path as the
  data, and is held by the FIFO output register under backpressure.
* `rx_vlan_drop`: one RX-clock pulse for a policy-denied frame whose raw
  terminal bad flag is 0, registered, i.e. a fixed one cycle after the raw
  terminal byte (aligned with the forwarded terminal beat).
* Reset: all new state has an explicit asynchronous active-high `rx_rst`.
* Added byte-retaining storage: 1 pipeline data byte + the 2 TCI bytes
  (3 of the 32 allowed).  Separately: 55 snapshot bits, 5-bit counter, 7
  classification flags, 6 output control/flag bits.

## Verification (`verif/tb_mac.sv`, `verif/run_tests.py`)

Black-box testbench on the 39 frozen ports with independent models:

* **TX scoreboard** – records every accepted input beat; each GMII burst is
  checked for 7x`55`, `D5`, every body byte, exact zero padding, and the FCS
  from a bit-serial CRC written from section 6.5 (self-checked against the
  B.7 vectors and `123456789`).  Length, body, padding and FCS mismatches are
  reported separately with offsets and the previous frame length.  IFG >= 12,
  `gmii_tx_er == 0`, and the `tx_fifo_*`/underflow event counts are checked.
* **RX scoreboard** – a software policy model classifies each injected frame
  from its bytes and the configuration visible on the snapshot edge; expected
  bytes/boundaries/terminal metadata are compared on every *presented* beat
  (also while stalled), stalled bundles must not change, any `tvalid` with no
  committed good frame outstanding is an error (prefix leak), and
  `rx_vlan_drop` samples are counted and position-checked in the RX domain.
  `rx_error_bad_fcs`, `rx_error_bad_frame`, `rx_fifo_good_frame` and
  `rx_fifo_overflow` event counts are compared with the stimulus ledger.

Scenarios (`+TEST=`), each run at several logic-clock rates (80/100/120/125/160
MHz) and RX/TX phases:

| Test | Content |
| --- | --- |
| `tx_lengths` | L = 14,15,42,58,59,60,61,64,100,256,1518; all-zero body; non-zero final byte before one pad; gaps every 7th byte; 17-cycle gap before last; random gaps; back-to-back sweep 14..70 |
| `tx_queue` | identical repeats, long->short, short->long, 59/60/61/58, bad->good, G.1 (A,B good, C bad, D good), 60-frame mixed good/bad burst, queue fill with stalled `tready` (8x1518 + 40x60) |
| `rx_basic` | good 60/61/80/1518, FCS bit flips, `rx_er` at body offsets 0/3/13/17/22/last and in the FCS, recovery, minimum-IFG back-to-back |
| `rx_policy` | 16 masks x 4 slots (+ non-member), all PCP/DEI, untagged allow/deny for several EtherTypes, S-tag, nested C/S, near-miss types, duplicates, invalid matching slot, priority flag vs list, reserved VID, bypass of every structure, address/payload look-alikes, 1518-byte tagged payload full of tag patterns, corruption x policy x bypass precedence |
| `rx_short` | body lengths 1..20 and 24 x {0800, 8100, 88A8} x inner {0800, 8100, 88A8} x enable x untagged flag, with tagged predecessors; short + bad FCS / `rx_er` |
| `rx_snapshot` | 10 single-field/enable edits (both directions) applied on wire octets 0,3,5,6,7,8,10,12,13,15,17,20 with next-frame check; every list slot removed/restored/unmasked individually; edits on 1..8-byte frames |
| `rx_backpressure` | D.3 (A007 stalled 13 cycles while 1016 queued), 150-cycle terminal stalls with later frames/bypass arriving, full-frame backpressure, random ready |
| `rx_overlap` | G.1 and G.2 with C = bad FCS, policy-denied, `rx_er`, 1518-byte bad FCS, S-tag, truncated tag; sink released while C is incomplete |
| `rx_overflow` | G.3 with 400-, 1518- and 97-byte frames (> 2 capacities offered with the sink held), retained frames byte-exact and ordered, overflow reported, no VLAN pulse, strict traffic afterwards |
| `reset` | coordinated asynchronous reset in TX padding, with queued TX frames, inside an RX C-tag header, with a stalled tagged terminal and queued frames, with denied/partial RX frames, both directions active; 4 release orders |
| `wrap` | 14 deterministic duplex batches of admitted/denied/corrupt/bad frames, > 3 FIFO capacities per direction |
| `duplex` | D.11 alternating admitted/denied RX with stalled sink while queued TX runs |
| `random` | 260 RX + 200 TX random frames (lengths 1..1518 / 14..1518, random policy, corruption, mid-frame edits on wire octets 0..23, IFG, ready, gaps), > 2 capacities each way |

Checker sensitivity was confirmed during development: with the starter FIFO
(feature in place) `tx_lengths`, `tx_queue`, `rx_overlap`, `rx_overflow`,
`wrap`, `duplex` and `random` fail; with the starter stub (FIFO repaired) all
policy/metadata tests fail.

### Results obtained here

* `./run.sh` (BENCH_SEED default 20260925): see `results.json` – 35/35 entries
  pass (Verilator elaboration, Yosys hierarchy/check, testbench build, 32
  simulations).
* `BENCH_SEED=7 ./run.sh`: 35/35 pass (log `run_seed7.log`).  The default seed
  was run three times on the final RTL with identical per-test outcomes
  (`run_final.log`, `run_default.log`; the last one produced `results.json`,
  about 250 s wall time on a loaded 16-core host, dominated by Yosys
  elaboration and the Verilator C++ build).
* `OBJCACHE= python3 evaluator/public_check.py T08 .` -> `PUBLIC_PASS T08`
  (this host has no `ccache`; without the variable the public script's
  Verilator make step fails for that host reason only).
* The SRAM-mapped netlist of the final RTL (`mapped.v` of iteration 2, 2 x
  `fakeram7_tdp_4096x32`) was additionally simulated with the same testbench
  and the pinned macro simulation model (Verilator, 2-state): 16/16 scenario
  runs passed (`tx_lengths`, `tx_queue`, `rx_basic`, `rx_policy`, `rx_short`,
  `rx_snapshot`, `rx_backpressure`, `rx_overlap` x2, `rx_overflow` x2, `reset`,
  `wrap`, `duplex`, `random` x2 at 80-160 MHz logic clock).  This manual check
  is not part of `run.sh` because it depends on the external EDA kit.

## Physical exploration (seed 11, 1 GHz on all three clocks, ASAP7 RVT, WC)

Commands actually run (`/opt/t08_eda/ppa.py`, ORFS, one job at a time):

```sh
python3 /opt/t08_eda/ppa.py --output /workspace/ppa_map_1 --map-only   # 2 macros inferred
python3 /opt/t08_eda/ppa.py --output /workspace/ppa_iter_1             # baseline: repair + feature
python3 /opt/t08_eda/ppa.py --output /workspace/ppa_iter_2             # final RTL
```

| Metric (routed, `ppa_reports/iterN_6_finish.rpt`) | iter 1: repair + feature | iter 2: final RTL |
| --- | ---: | ---: |
| SRAM macros inferred | 2 | 2 |
| Synthesised cells / flop cells | 3138 / 655 | 3120 / 639 |
| Setup WNS / TNS | 0 / 0 | 0 / 0 |
| Worst setup slack | +156.84 ps | +167.27 ps |
| Worst hold slack | **-1.48 ps** (rx FIFO write address) | +11.16 ps |
| Min period logic / rx / tx | 823.3 / 843.2 / 656.5 ps | 824.1 / 832.7 / 690.8 ps |
| Routed DRC violations | 0 | 0 |
| Design area (macros 18,956 um2 included) | 20,073 um2 | 20,071 um2 |
| Total power (tool default activity) | 12.9 mW (macros 85.4 %) | 12.9 mW (macros 85.6 %) |

Changes between the two iterations: (a) RAM write enable reduced to
`valid && !full` (removes the `full_wr`/drop terms from the longest rx-clock
path, which ends at the 32 write-mask pins of the macro); (b) the 16-bit
registered copy of the terminal TCI in the admission block was replaced by
gating the already existing TCI register with the registered `tagged` flag
(-16 flops).  The two macros account for ~94 % of area and ~85 % of power, so
standard-cell changes move the totals by well under 1 %; the useful effect is
timing margin (seed 11: both setup and hold met in iteration 2).  The bulky
ORFS work directories were deleted after copying the final timing/power,
synthesis-statistics and DRC reports, the SDC and the mapping script of both
iterations to `ppa_reports/`.  These are
single-seed local measurements, not benchmark scores; seeds 29/47 were not run
locally and may differ by a few picoseconds.

Ideas considered but not implemented for lack of verification time: an
always-enabled (next-address) FIFO read port to remove Yosys' read-enable
emulation registers, and a registered `full` flag.

## Known limitations

* The inherited FIFO/MAC blocks keep their upstream synchronous reset
  style (`if (rst)` inside clocked blocks, plus the existing asynchronous reset
  synchronisers); they reach their reset state on the first clock edge inside
  the coordinated reset, which the contract guarantees (>= 8 cycles, clocks
  running).  Only the new admission block uses true asynchronous reset flops.
* Single-domain reset, MII mode, PTP/PFC options and jumbo frames are outside
  the contract and were not verified.  Legacy non-frame FIFO modes are
  preserved in the source but not simulated.
* The snapshot edge is the edge that samples the raw decoder's first valid
  byte (6 RX cycles after the edge sampling the first body octet on GMII);
  a pin change applied on that same wire octet is therefore visible, a change
  one cycle later is not.
* Local physical data is one seed with tool-default switching activity; no
  gate-level-activity power run was made.
* No formal CDC analysis was run; the CDC structure (gray pointers,
  toggle/ack commit pointer, event toggles) is the supplied one.
