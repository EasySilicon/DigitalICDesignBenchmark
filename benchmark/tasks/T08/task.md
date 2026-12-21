# T08 · 1GbE MAC Post-silicon Repair and VLAN Admission

## Design requirements

Repair frame handling in the supplied full-duplex MAC and implement RX VLAN admission. Preserve the GMII and AXI-Stream interfaces, clock crossings and frame FIFOs. The detailed requirements retain their section numbers for cross-reference.

[Ports](#interface-definition) · [Encodings](#parameters-and-encodings) · [RTL limits](#rtl-resource-limits) · [Scoring](#acceptance-and-scoring) · [Resources and time](#simulation-resources-and-time-limits)

Specification revision: 3.0-frame-transactions.
Status: frozen task in the v0.3 T01–T10 suite.
Language: the English requirements below are normative.

### 1. Reading contract and mission

#### 1.1 What this task asks you to do

Modify the supplied full-duplex 1GbE MAC with asynchronous frame FIFOs. Each AXI-Stream transfer carries one octet. The physical side uses eight-bit GMII at a nominal 125 MHz.

- Repair ticket: restore TX/RX frame-atomic retention when frames overlap. Preserve complete good frames and discard bad frames in full. The regression may involve multiple statements and extends beyond the TX tail.
- Feature ticket: implement single-C-tag RX admission with frame-atomic terminal metadata. No VLAN bridge or complete NIC is required.

Preserve the MAC and frame-FIFO architecture and working TX, RX, FIFO, reset and CDC behavior. You may refactor control logic and add synthesizable modules. Do not specialize the design to the test inputs, download a replacement MAC or solution, or inspect other submissions, hidden tests or reference RTL. Keep upstream copyright notices and `LICENSE.upstream`.

#### 1.2 Scope of the specification

This document defines all required byte orders, CRC conventions and admission decisions. No external IEEE document is needed. Interface names do not add features. Explicit requirements take precedence over examples, diagrams, glossary entries and broken starter behavior.

The rules apply to all legal addresses, payload bytes and traffic sequences. The public scenarios illustrate boundaries without enumerating the hidden tests. Preserve excluded legacy parameter modes where practical. You need not implement or verify them.

#### 1.3 Requirement language

MUST and MUST NOT identify obligations.
MAY identifies a permitted implementation choice.
SHOULD identifies recommended verification or reporting practice.
An obligation qualified by valid applies only when that valid signal is asserted.
An accepted beat means valid and ready are both high at the sampling edge.
An emitted wire octet means the relevant GMII enable is high at its clock edge.
Invalid-cycle payload values are not an additional correctness obligation.
Unknown stimulus values are not used to define a legal frame.
A checker must not interpret an unqualified output as a meaningful result.
Every comparison in this task is byte-exact unless explicitly stated otherwise.

#### 1.4 Revision and experiment boundaries

This revision strengthens the frame-transaction repair ticket and its stress coverage.
It does not broaden GMII, add another protocol feature or change the top ports.
It does not change the 120-minute budget or functional scoring maximum.
Previously launched trials retain their original copied inputs and frozen judges.
Do not compare repair difficulty across revisions as if inputs were identical.
Record the specification revision and starter checksum with every new trial.
A result from the old short specification remains an old-revision pilot result.
Do not silently overwrite it with a result attributed to this revision.
No official routed PPA points exist until a T08 reference is frozen.
Synthesis cell counts are evidence, not routed PPA scores.
The reference and power workload are frozen under the PPA target below.
For PPA, all three clock periods are 1,000 ps; equal frequency does not make them synchronous.
IO timing is constrained to each port's owning domain; asynchronous resets are false paths.
Functional acceptance still uses 125 MHz TX/RX and 80–160 MHz logic_clk.
Already completed trials retain their input files; later PPA evaluation records this policy separately.

#### 1.5 FIFO memory implementation and physical evaluation

The physical policy is 2.0-lambdapdk-tdp-1ghz.
The repair and VLAN feature tickets are unchanged by this physical policy.
SRAM integration is not an additional feature ticket or a required hand-written macro wrapper.
You may retain generic synthesizable FIFO memory arrays in your submitted RTL.
The evaluator uses automatic Yosys memory mapping, not edits to a candidate's source.
Eligible synchronous memories use the pinned fakeram7_tdp_4096x32 model from lambdapdk.
The upstream model revision is 15c783cc336ca002d2c31adfd2c2b14b363c66cf.
Each physical macro has 4,096 words of 32 bits and two independent positive-edge clocks.
The evaluation mapping uses one port for writing and the other for reading.
Each TX/RX FIFO must retain its 4,096-entry capacity and all required data and metadata bits.
Physical width padding is charged as macro area and power; unused bits are not free.
Do not shrink a FIFO, remove metadata or add a second frame buffer to obtain a mapping.
Do not introduce an unresolved black box or simulator-only substitute into rtl/files.f.
No external download is needed to use generic arrays or complete the functional task.

The macro's read is synchronous, not a combinational first-word-fall-through read.
Its registered read output can absorb a compatible existing RTL read register.
Mapping must not blindly add another read cycle or misalign valid, last, user and metadata.
The model does not promise output retention when its chip enable is low.
The evaluation mapping keeps the read port enabled and implements required stall retention externally.
Invalid or unwritten memory values must not be consumed as valid frame data.
Cross-port same-address read/write behavior is not a valid-data forwarding mechanism.
Full/empty protection, tentative-frame rollback and publication must remain correct across clocks.
An implementation may adjust pipeline latency only within the existing external behavior contract.
It must preserve throughput, backpressure stability, frame atomicity and the raw-decoder snapshot anchor.
There is still no fixed system-to-wire or receive-to-delivery startup latency requirement.

Functional acceptance retains nominal 125 MHz GMII and the stated 80–160 MHz system-clock profiles.
Physical evaluation constrains logic_clk, tx_clk and rx_clk to independent 1,000 ps periods.
Successful functional simulation or SRAM inference does not prove 1 GHz setup/hold closure.
The evaluator checks mapped behavior before qualifying a reference for physical comparison.
It measures routed timing with parasitics and includes the complete placed macro footprint.
Power uses a checked gate-level activity workload with both standard-cell and SRAM Liberty models.
Standard-cell timing uses WC; SRAM timing uses its published TT 0.7 V/25 C research model.
Power uses TT models; no SRAM SS/FF characterization is invented.
This is mixed-corner predictive research PPA, not a manufacturable SRAM or silicon signoff claim.
DRC covers routed interconnect and macro pin access, not internal SRAM layout DRC or full LVS.
Reference and candidate physical comparisons must use the same model and policy version.
An unsupported mapping is reported with its cause, not silently substituted into a different baseline.
Mapping infrastructure errors do not turn otherwise passing functional tests into functional failures.
The reference completed functional qualification and all three routed/power seeds on 2026-10-08.
No official PPA score may be claimed before that reference is frozen.
Historical trial inputs and functional scores are not rewritten by this policy update.

### 2. Supported Ethernet profile

#### 2.1 Wire-side scope

GMII transports one complete octet on each enabled clock cycle.
TX and RX have separate clocks.
Each nominal GMII clock period is 8 ns.
The task is full duplex; TX and RX may be active simultaneously.
There is no collision input and no collision arbitration.
There is no receive-ready signal at the GMII boundary.
There is no source-synchronous nibble mode at the fixed top.
There is no PHY negotiation sequence to implement.
There is no host driver or software register bus to implement.
The system supplies policy inputs directly in the receive clock domain.
Optional upstream functions remain disabled by the fixed wrapper.
Do not infer required PAUSE handling from familiar EtherType values.
Do not infer destination filtering from familiar multicast address values.

#### 2.2 Supported fields

The preamble is seven octets of hexadecimal 55.
The start-frame delimiter is one octet of hexadecimal D5.
The body begins with six destination-address octets.
Six source-address octets follow.
The next two octets are the outer type/length field.
An outer field of 8100 identifies the single C-tag format in this task.
A C-tag adds two TCI octets and two inner type octets.
The body includes all application bytes and any MAC padding.
The FCS consists of four CRC octets after the body.
The FCS is not part of the system-side body stream.
Preamble and SFD are not part of the system-side body stream.
All octet offsets in this document are relative to the first body octet.

#### 2.3 Deliberate exclusions

No PHY, PCS or PMA implementation is required.
No autonegotiation or link-training state machine is required.
No MDIO register bank or transaction engine is required.
No RGMII double-data-rate interface is required.
No half-duplex backoff or collision behavior is required.
No PAUSE, PFC or traffic-class scheduler is required.
No timestamp insertion or timestamp sideband is required.
No destination-address table or multicast filter is required.
No IPv4, IPv6, TCP or UDP checksum computation is required.
No VLAN insertion, stripping or rewriting is required.
No S-tag or QinQ admission support is required.
No jumbo-frame promise is added.
No multi-queue routing or host DMA feature is added.
No IEEE certification claim is made by passing this task.

#### 2.4 Size terminology

L is the submitted TX body length in octets.
W is the transmitted body length after padding.
For a good TX frame, W equals max(L, 60).
The DA-through-FCS length is W + 4.
The enabled GMII burst length is W + 12.
The extra twelve octets are seven preamble, one SFD and four FCS.
The IFG is idle time and is not included in any of those lengths.
Supported good TX inputs have 14 <= L <= 1518.
Supported ordinary RX bodies have 60 <= L <= 1518.
The RX body length includes an existing VLAN tag.
Short RX headers are exercised to define admission parsing and recovery.
They do not create a new general-purpose MAC runt policy.
A tagged body of 1518 produces 1522 DA-through-FCS octets.
The task's body bounds are explicit, not a request for full IEEE length policing.
Do not reject an otherwise allowed body solely by inventing a stricter type-specific maximum.

### 3. Architecture and ownership

#### 3.1 Supplied blocks

mac_1g_repair is the frozen public top.
eth_mac_1g_fifo connects system streams to asynchronous frame FIFOs.
eth_mac_1g connects the byte transmit and receive engines.
axis_gmii_tx serializes a committed TX frame onto GMII.
axis_gmii_rx removes wire overhead and reports receive errors.
axis_async_fifo stores bytes and frame commit boundaries across clocks.
axis_async_fifo_adapter adapts the existing FIFO interfaces.
axis_adapter is retained as part of the supplied generic library.
lfsr supplies the existing hardware CRC primitive.
rx_vlan_admission is a deliberately unimplemented feature stub.
The supplied source exceeds 3,000 lines before your changes.
Most of that source is working infrastructure, not missing logic to rewrite.

#### 3.2 Fixed wrapper settings

The system data width is eight bits.
There is no external tkeep port; each accepted beat is one whole byte.
TX and RX are configured as frame FIFOs.
TX and RX FIFO depths are each 4,096 byte entries.
TX padding is enabled.
The configured minimum DA-through-FCS frame length is 64 bytes.
The configured TX IFG is twelve TX clock cycles.
TX and RX datapaths are enabled.
The fixed wrapper selects GMII, not MII.
The fixed wrapper enables both GMII clocks continuously.
Oversize-frame and bad-frame dropping remain enabled.
TX does not silently drop a legal frame merely because a ready handshake stalls.
RX can drop a whole incoming frame when the receive queue fills.

#### 3.3 Feature integration provided by the fixture

The stub is placed after raw RX decoding and before the RX frame FIFO.
The surrounding RX metadata path has already been widened to eighteen bits.
This wiring is scaffolding, not an implementation of admission.
The feature must supply the decision, snapshot, metadata and event behavior.
A compact feature implementation can be legitimate.
There is no required minimum number of newly written RTL lines.
The complexity being tested is correct integration and verification, not source padding.
Do not mistake a wide FIFO for a separate metadata queue.
Do not bypass the frame FIFO to emit a header early.
Do not clear the raw MAC bad indication to admit a corrupt frame.

#### 3.4 Frame ownership stages

A physical RX frame is a GMII enabled burst with its wire overhead.
A decoded RX frame is the body stream produced by the MAC.
A tentative RX frame is data written before its commit decision.
A committed RX frame is an accepted good frame visible to the FIFO read side.
A delivered RX frame is a committed frame fully accepted by the system consumer.
These stages are not interchangeable.
FIFO commit precedes completion of system-side delivery.
A frame can be policy-admitted but later discarded for lack of FIFO capacity.
A policy-denied frame never becomes a committed good frame.
A bad-FCS frame never becomes a committed good frame.
Reset can discard both tentative and committed-but-undelivered state.
No pre-reset fragment may be completed using post-reset bytes.

### 4. Clock and reset contract

#### 4.1 Clocks

logic_clk owns the system AXI-Stream interfaces.
tx_clk owns GMII TX outputs.
rx_clk owns GMII RX inputs and direct configuration inputs.
tx_clk and rx_clk are nominally 125 MHz.
Acceptance may vary logic_clk from 80 to 160 MHz.
Clock phases are independent.
Equal nominal frequencies do not imply coincident edges.
A correct design does not require an integer clock ratio.
A correct design does not use the order of testbench always blocks as a CDC mechanism.
Do not create a newly gated or generated clock for the feature.
Use the receive clock for admission state.
Carry terminal metadata through the same CDC path as its frame data.

#### 4.2 Reset stimulus

logic_rst, tx_rst and rx_rst are asynchronous and active high in their
respective logic_clk, tx_clk and rx_clk domains. Asserting any of these resets
takes effect without waiting for a clock edge. Deassertion does not itself
advance normal state; each domain resumes normal operation on its next rising
clock edge. This is equivalent to sequential reset behavior written as
`always @(posedge domain_clk or posedge domain_rst)`; it is not a synchronous
active-high reset contract.
The environment asserts all three as a coordinated reset.
Assertion lasts at least eight cycles of the slowest active clock.
Each reset is released on its own domain's falling edge.
Release order may differ between runs.
Correctness must not depend on simultaneous release.
The environment leaves a settling interval before starting new traffic.
Independently resetting only one domain is outside the contract.
Do not add a promise about single-domain reset recovery to pass this task.
Configuration pins are environment-owned inputs and are not reset by the DUT.

#### 4.3 Reset consequences

Reset discards queued and partial frames, snapshots, partial headers and TCIs, and pending policy decisions. Clear the monitor's expected queue as well. Old terminal metadata must never attach to a new frame, and no old drop pulse may appear after reset settles.

Reset may interrupt a stalled RX output, TX padding or TX FCS. An aborted wire burst does not count as a completed good frame. After coordinated reset settles, new legal frames must work normally.

#### 4.4 CDC constraints

Do not sample asynchronous TCI bits directly at logic_clk.
Do not synchronize each TCI bit independently and assume a coherent word.
Do not use a free-running RX register as the metadata for a delayed frame.
Do not add an unsynchronized RX pulse as a logic-domain status.
The rx_vlan_drop port is deliberately an RX-domain event.
Existing FIFO status ports retain their existing CDC implementation.
The metadata path must preserve byte ordering and frame association.
A pipeline stage may change latency but must not change throughput or semantics.
Use the supplied proven FIFO machinery unless a necessary change is independently verified.

### 5. System stream protocol

#### 5.1 Transfer and stability

A system-side byte transfers on a rising logic_clk edge with valid=1 and ready=1.
No transfer occurs when either condition is false.
tlast marks the last transferred byte of a body.
The producer may pause between successive accepted bytes.
A pause does not terminate a frame.
A stalled producer keeps valid asserted until the beat is accepted or reset intervenes.
Data, last and user remain stable throughout that stall.
For RX output, tagged and TCI are part of the stalled payload bundle.
ready need not remain constant across a frame.
A monitor must index bytes by accepted transfers, not by clock cycles.
A last value on an invalid cycle is not a frame boundary.

#### 5.2 TX input

TX bytes begin at the destination address.
TX bytes end at the submitted body end.
The input contains neither preamble nor SFD.
The input contains no externally appended FCS.
If short, the input need not include padding.
The MAC adds required zero padding on the wire.
A good frame has tuser=0 on its accepted terminal beat.
tuser=1 on that beat requests bad-frame discard.
Terminal bad-frame marking is the frame-FIFO contract.
Nonterminal user values are not a new per-byte corruption protocol.
Legal input gaps must not become wire gaps.
The TX frame FIFO provides store-and-forward isolation from those input gaps.

#### 5.3 RX output

RX bytes contain the decoded body including received padding.
RX bytes contain an admitted VLAN tag unchanged.
RX bytes contain neither preamble nor SFD nor FCS.
A delivered good frame has rx_axis_tuser=0.
A rejected or corrupt frame emits no accepted output bytes.
A rejected or corrupt frame must not appear as a valid output prefix either.
A valid nonterminal beat has tagged=0 and TCI=0.
An admitted single-C-tag terminal beat has tagged=1 and its original TCI.
An untagged terminal beat has tagged=0 and TCI=0.
A bypass terminal beat has tagged=0 and TCI=0 even if its bytes contain a tag.
Metadata is qualified by valid and last.
Invalid-cycle metadata values are not separately constrained.
A terminal beat stalled by ready=0 must retain its complete metadata.

### 6. Frame-integrity repair ticket

#### 6.1 Post-silicon symptom dossier

A boundary-management change left a coupled multi-site regression.
Isolated valid TX/RX frames and ordinary padding/CRC tests can pass.
Field captures show a queued good frame disappearing after a later bad frame.
Another capture releases RX backpressure while a following corrupt body is arriving.
That capture can expose data before the following frame's integrity is known.
FIFO-pressure recovery can affect good frames retained before the overflowed frame.
Long-running traffic and circular-address reuse must not change these obligations.
These symptoms require overlapping transactions, not just an unusual packet value.
An isolated smoke pass therefore cannot close this repair ticket.
The starter is intentionally defective; it is not the normative oracle.
No source location, change list or corrected patch is supplied to the candidate.
Do not assume all symptoms arise from one assignment.
Restore atomic retention, publication and discard for both TX and RX.
Preserve padding/FCS, IFG, terminal metadata, reset and cross-clock behavior.
A diagnostic report should distinguish body length, body content and FCS failures.
Do not report every mismatch merely as an opaque CRC failure.

#### 6.2 Required TX wire sequence

For each accepted good body, emit seven 55 octets.
Emit D5 immediately after the seventh preamble octet.
Emit every submitted body octet once, in order.
If L < 60, emit exactly 60-L zero octets.
If L >= 60, emit no padding octets.
Emit four FCS octets immediately after the last body or padding octet.
Keep gmii_tx_en high throughout this sequence.
Keep gmii_tx_er low for every octet of a valid transmission.
Do not insert a bubble between payload and padding.
Do not insert a bubble between padding and FCS.
Do not duplicate the last payload byte as the first pad byte.
Do not omit the last payload byte when entering a tail phase.
Do not count FCS octets as padding.
Do not count preamble or SFD toward the minimum body size.
Each frame uses a fresh CRC initial state.
A preceding frame's final CRC state must not seed the next frame.

#### 6.3 Length boundaries

| Submitted length L (bytes) | 14 | 42 | 58 | 59 | 60 | 61 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Zero padding bytes | 46 | 18 | 2 | 1 | 0 | 0 |

Count emitted body bytes, excluding FCS. Apply the same rule at all supported lengths. Preserve every submitted byte, including a final zero. Identical inputs must produce identical wire content regardless of preceding frames.

#### 6.4 CRC arithmetic

The reflected CRC polynomial is hexadecimal EDB88320.
The initial 32-bit state for each body is FFFFFFFF.
Process body octets in their wire order.
Within each octet, process bit zero first.
For each bit, compute the XOR of the current CRC bit zero and that data bit.
Shift the state right by one.
If the XOR was one, XOR EDB88320 into the shifted state.
Keep the state to 32 bits.
Process every padding zero using exactly the same operation.
Do not process preamble or SFD.
Do not process IFG idle cycles.
Complement all 32 state bits after the last body/pad octet.
The complemented result is the numeric FCS.
Transmit FCS bits 7:0 as the first FCS octet.
Transmit FCS bits 15:8 as the second FCS octet.
Transmit FCS bits 23:16 as the third FCS octet.
Transmit FCS bits 31:24 as the fourth FCS octet.
Do not byte-swap the input addresses to match a software CRC API.
Do not append zeros after computing the FCS.

#### 6.5 Neutral CRC pseudocode

This pseudocode describes a mathematical oracle, not a hardware patch.

```text
state = 0xFFFFFFFF
for octet in transmitted_body_including_padding:
    for bit_index in 0..7:
        feedback = (state & 1) XOR ((octet >> bit_index) & 1)
        state = state >> 1
        if feedback == 1:
            state = state XOR 0xEDB88320
        state = state & 0xFFFFFFFF
fcs = state XOR 0xFFFFFFFF
wire_fcs = [(fcs >> (8*k)) & 0xFF for k in 0..3]
```

The oracle must be independent of the DUT lfsr module.
A bit-serial implementation is sufficient for verification.
A software library may be cross-checked against these conventions.
A library's empty-input value does not by itself prove its byte-order convention.
Verification should compare each captured body byte before checking FCS.
Otherwise a mutually compensating body and CRC error can hide a defect.

#### 6.6 IFG and queue interaction

After the fourth FCS octet, gmii_tx_en becomes zero.
At least twelve TX clock sampling edges have tx_en=0 before the next preamble.
gmii_tx_er is zero during ordinary idle.
Idle gmii_txd values are not meaningful packet data.
Do not require a fixed system-to-wire start latency.
Asynchronous FIFO synchronization changes that latency.
Preserve the supplied nominal queued-frame throughput.
Do not serialize traffic unnecessarily in a new host-side controller.
A legal complete queued frame must eventually transmit.
A TX frame marked bad is dropped atomically before wire transmission.
The following queued good frame must not inherit the bad frame's state.
A coordinated reset starts a new TX CRC epoch.
No token-budget mechanism is part of the TX RTL contract.

#### 6.7 Frame transactions under overlapping traffic

Bytes accepted for an incomplete frame are not a deliverable committed frame.
A terminal bad indication discards only the frame to which it belongs.
Discarding a later frame MUST NOT revoke an earlier complete good frame.
An overflowed RX frame MUST NOT overwrite or revoke previously retained good frames.
An earlier frame's visibility may be delayed by synchronization or backpressure.
Such delay does not turn that complete good frame into disposable speculative data.
After a stalled sink resumes, every retained good frame MUST eventually appear once.
No prefix of a terminally bad, policy-denied or overflowed frame may escape.
No duplicate, splice or stale terminal metadata is permitted after discard recovery.
These rules apply before, across and after circular storage address reuse.
You may redesign boundary management but MUST retain safe clock-domain transfer.
Do not bypass frame atomicity by turning frame FIFOs into cut-through byte FIFOs.
Do not assume identical clocks, coincident edges or an idle cycle between AXI frames.
No requirement depends on a particular internal pointer or register name.
Appendix G defines additional observable stress obligations without prescribing a patch.

### 7. RX decoding and protection

#### 7.1 Ordinary wire stimulus

The environment supplies seven 55 octets followed by D5.
It then supplies the body octets and four correct FCS octets.
gmii_rx_dv remains high over the entire burst.
gmii_rx_er is zero for an ordinary good frame.
The environment supplies at least twelve idle RX cycles between frames.
Payload and addresses may contain arbitrary byte values.
Data patterns resembling preamble inside a body are ordinary data.
Data patterns resembling a VLAN tag inside payload are ordinary data.
The task does not require synchronization on arbitrary malformed preambles.
It does not require link recovery after an unmodelled PHY fault.

#### 7.2 Corruption

Bad FCS causes whole-frame discard.
A GMII receive error in the body causes whole-frame discard.
Existing error status behavior is preserved.
A GMII error may terminate the decoded raw stream early.
Do not assume a bad raw stream always ends at the physical body's final octet.
Use decoded valid-last to track the internal frame boundary.
A policy decision must never clear a raw MAC bad flag.
A corrupt frame followed by a good frame must not splice into that good frame.
An error does not authorize dropping all subsequent frames.
Do not require a bad-FCS event for every body-error abort.
MAC bad-frame and bad-FCS events are related but not identical.
Policy event precedence uses the raw terminal bad flag, not a delayed logic-domain event.

#### 7.3 Short headers

Enabled admission rejects a decoded body shorter than fourteen bytes.
A complete non-C-tag header ends at offset thirteen.
An enabled C-tag requires a body of at least eighteen bytes.
A body ending at offset seventeen has a complete C-tag header.
The last sampled header byte participates in classification.
A body ending at offset sixteen does not have a complete inner type.
A missing header byte is not implicitly zero.
A bypass frame does not acquire these new policy rejections.
Do not add a broader runt filter under the name of VLAN admission.
Existing MAC/FCS protection still applies to short decoded input.

#### 7.4 Capacity and ordering

GMII reception cannot be paused by the logic consumer.
The configured receive frame FIFO has finite capacity.
When capacity is sufficient, each admitted good frame is delivered once.
Admitted good frames retain arrival order.
When capacity is exhausted, complete incoming frames may be discarded.
Overflow must not corrupt earlier committed frames.
Overflow must not expose a partial current frame.
Denied frames must not leave uncommitted fragments ahead of a later frame.
The queue must drain after the consumer becomes ready.
No exact number of buffered maximum-size packets is promised by this specification.
RAM capacity, in-flight pipeline bytes and synchronization latency differ.
A capacity test must not invent an exact threshold from a simple 4096/L division.
No new full-packet RAM may be added to avoid the frame-atomic design problem.

### 8. Configuration snapshots

#### 8.1 Inputs and packing

cfg_vlan_enable selects enabled policy versus bypass.
cfg_accept_untagged permits enabled untagged frames.
cfg_accept_priority permits enabled single-C-tag VID zero.
cfg_vlan_valid contains four independent validity bits.
cfg_vlan_vids contains four twelve-bit VID entries.
Entry zero occupies bits 11:0.
Entry one occupies bits 23:12.
Entry two occupies bits 35:24.
Entry three occupies bits 47:36.
Validity bit i qualifies entry i.
All configuration inputs are synchronous to rx_clk.
There is no bus transaction, address decode or software-visible commit register.
The environment drives stable values with normal setup and hold.

#### 8.2 Snapshot boundary

Snapshot every configuration field together at the first decoded valid body byte.
This is not the SFD edge.
This is not necessarily the first physical GMII body-byte edge.
This is not the first delivered logic-domain output beat.
The snapshot anchor is the supplied raw MAC boundary; new pipelines must not move it.
The snapshot remains authoritative until that decoded frame terminates or reset aborts it.
A decoded-stream bubble does not resnapshot configuration.
A mid-frame policy change affects only the next frame.
A mid-frame list change affects only the next frame.
A mid-frame enable change affects only the next frame.
A change meeting setup and hold on the first-byte edge is visible in that snapshot.
A change after that edge is not retroactive.
Snapshot contents do not depend on whether the frame is later admitted.
A denied or corrupt frame still ends the snapshot's lifetime.

#### 8.3 Configuration match rules

The list match is the OR of all qualified equalities.
There is no first-match ordering or priority among slots.
Duplicate valid entries do not create duplicate delivery.
Duplicate valid entries do not create multiple drop pulses.
An invalid matching entry cannot admit a frame.
An invalid entry's value has no effect on matching.
A valid reserved VID entry does not override the reserved-VID rejection.
A valid VID-zero entry does not override the priority flag.
The untagged flag is independent of ordinary VID-list membership.
The priority flag is independent of ordinary VID-list membership.

### 9. Exact VLAN admission decision

#### 9.1 Header positions and byte order

Offsets 0 through 5 are DA.
Offsets 6 through 11 are SA.
Offset 12 is the high octet of the outer field.
Offset 13 is the low octet of the outer field.
For a C-tag, offset 14 is the high octet of TCI.
For a C-tag, offset 15 is the low octet of TCI.
Offset 16 is the high octet of the inner type.
Offset 17 is the low octet of the inner type.
The numeric value 8100 appears as bytes 81 then 00.
The numeric value A007 appears as bytes A0 then 07.
Do not apply the FCS little-octet serialization rule to header fields.
Do not search for 8100 at any offset other than the defined outer field.

#### 9.2 Ordered enabled policy

First reject if the decoded body has fewer than fourteen bytes.
Then examine the complete outer field.
Outer 88A8 is unsupported S-tag and is rejected.
Outer fields other than 8100 and 88A8 are untagged.
Such untagged frames are admitted exactly when accept_untagged is one.
This includes IEEE type/length values with a numerical length interpretation.
No payload-length validation is added for those values.
Outer 8100 requires at least eighteen decoded body bytes.
An incomplete C-tag is rejected even if its observed TCI happens to match.
Inner 8100 is a nested C-tag and is rejected.
Inner 88A8 is a nested S-tag and is rejected.
Other inner values pass the tag-structure check.
Extract VID from the low twelve TCI bits.
VID 4095 is always rejected.
VID zero is admitted exactly when accept_priority is one.
VIDs one through 4094 are admitted exactly when the qualified list matches.
Later allow conditions cannot override an earlier structural rejection.
No additional address, PCP, DEI or IP policy is introduced.

#### 9.3 TCI decomposition

PCP is TCI bits 15:13.
DEI is TCI bit 12.
VID is TCI bits 11:0.
PCP ranges from zero through seven.
DEI is zero or one.
Ordinary VID matching ignores PCP and DEI.
Priority VID-zero admission also ignores PCP and DEI.
Reserved VID rejection also ignores PCP and DEI.
For an admitted C-tag, terminal TCI preserves every original bit.
Do not reconstruct TCI from the matched list entry.
Do not zero PCP or DEI when forwarding terminal metadata.
Do not use tagged=1 for an admitted untagged frame.

#### 9.4 Bypass

A snapshot with enable=0 bypasses all admission policy checks.
It does not bypass raw MAC error detection.
It does not bypass FIFO capacity and oversize protection.
It preserves all body bytes, including tags.
It reports tagged=0 and TCI=0.
It emits no VLAN-drop event.
A bypass S-tag is not rejected by this feature.
A bypass nested tag is not rejected by this feature.
A mid-frame change to enable=1 cannot convert that frame into an enabled frame.
The next decoded frame takes its own snapshot.

### 10. Atomic drop and metadata

#### 10.1 Internal user bundle

The RX feature/FIFO user bundle has eighteen bits.
Bit 17 is terminal tagged.
Bits 16:1 are terminal TCI.
Bit zero is the bad-frame marker.
The symbolic packing is {tagged, TCI[15:0], bad}.
Only bit zero is the bad-frame mask.
A nonzero TCI is not a bad-frame condition.
An asserted tagged bit is not a bad-frame condition.
Admitted valid nonterminal bytes have no terminal metadata.
A terminal policy rejection sets bad in addition to any raw MAC bad flag.
The exact internal module hierarchy is not a functional acceptance condition.
The frozen top names and widths are a condition.

#### 10.2 Rollback semantics

Raw RX bytes may be written tentatively before the policy is fully known.
The existing frame FIFO commits only a good terminal frame.
Mark a rejected frame bad at its terminal boundary.
The FIFO then discards all of that tentative frame.
Do not suppress only the terminal byte.
Do not suppress all raw valid bytes while leaving stale FIFO frame state.
Do not output a denied header and retract it later.
Do not leak a denied prefix during system-side ready=1.
Do not merge two tentative frames into one committed frame.
A bounded pipeline may delay the terminal marker with its data.
It must preserve all boundaries and sustain one decoded byte per RX cycle.
There is no raw ready input that can pause the MAC.

#### 10.3 VLAN-drop event

rx_vlan_drop is sampled in the receive clock domain.
For a policy-rejected frame with raw terminal bad=0, emit exactly one cycle high.
The event may align with the terminal byte.
Alternatively it may have a fixed delay of at most two RX cycles.
Do not emit a pulse when the first forbidden field is merely observed.
A later raw MAC error can still take precedence.
A policy-denied and MAC-bad frame emits no VLAN-drop event.
A bad-FCS and policy-denied frame emits no VLAN-drop event.
A FIFO overflow alone need not emit a VLAN event.
A policy event is not a proof that the FIFO had free space.
Admitted frames emit no VLAN event.
Bypass frames emit no VLAN event.
Idle cycles emit no VLAN event.
Reset-aborted frames emit no VLAN event after reset settling.
Continuous high over two cycles counts as two samples and violates the one-cycle rule.

#### 10.4 Metadata and backpressure

Metadata crosses with the terminal byte's frame commit.
A later RX frame cannot replace metadata on an earlier stalled output frame.
TCI must not be read from the live configuration list on delivery.
TCI must not be read from a global most-recent-frame register on delivery.
A terminal byte presented with ready=0 remains terminal.
Its data, user, tagged and TCI remain stable.
When ready becomes one, that same byte and metadata transfer once.
The next output frame begins with zero terminal metadata.
Reset cancels a stalled terminal beat and its old metadata.
No metadata-only output transaction exists.

## Interface definition

Top module `mac_1g_repair`. I denotes an input and O an output.

| Signal | I/O | Width (bits) | Clock domain | Description |
| --- | --- | --- | --- | --- |
| `logic_clk` | I | 1 | `logic_clk` | Owns both external AXI-Stream interfaces. |
| `logic_rst` | I | 1 | `logic_clk` | Coordinated traffic-epoch reset. |
| `tx_clk` | I | 1 | `tx_clk` | Owns GMII transmit octets. |
| `tx_rst` | I | 1 | `tx_clk` | Aborts an in-flight TX wire frame. |
| `rx_clk` | I | 1 | `rx_clk` | Owns receive octets and policy snapshots. |
| `rx_rst` | I | 1 | `rx_clk` | Cancels decoded-frame and snapshot state. |
| `tx_axis_tdata` | I | 8 | `logic_clk` | Next submitted body octet. |
| `tx_axis_tvalid` | I | 1 | `logic_clk` | Producer presents one body beat. |
| `tx_axis_tlast` | I | 1 | `logic_clk` | Marks submitted body end. |
| `tx_axis_tuser` | I | 1 | `logic_clk` | One marks a bad TX frame for discard. |
| `tx_axis_tready` | O | 1 | `logic_clk` | Indicates capacity to accept this input beat. |
| `rx_axis_tdata` | O | 8 | `logic_clk` | Delivered body octet including tag and padding. |
| `rx_axis_tvalid` | O | 1 | `logic_clk` | A committed frame byte is available. |
| `rx_axis_tlast` | O | 1 | `logic_clk` | Last body byte, not FCS. |
| `rx_axis_tuser` | O | 1 | `logic_clk` | Bad-frame bit; delivered good frames use zero. |
| `rx_axis_tready` | I | 1 | `logic_clk` | Permits one delivered byte transfer. |
| `rx_axis_tagged` | O | 1 | `logic_clk` | One only for an admitted enabled single C-tag. |
| `rx_axis_tci` | O | 16 | `logic_clk` | Numeric original TCI of admitted enabled C-tag. |
| `gmii_rxd` | I | 8 | `rx_clk` | Next physical receive octet. |
| `gmii_rx_dv` | I | 1 | `rx_clk` | High throughout preamble, body and FCS. |
| `gmii_rx_er` | I | 1 | `rx_clk` | Marks physical receive error. |
| `gmii_txd` | O | 8 | `tx_clk` | Serialized preamble, SFD, body, padding or FCS. |
| `gmii_tx_en` | O | 1 | `tx_clk` | High from first preamble through fourth FCS. |
| `gmii_tx_er` | O | 1 | `tx_clk` | Zero for valid transmissions and ordinary idle. |
| `cfg_vlan_enable` | I | 1 | `rx_clk` | One enables policy; zero bypasses policy. |
| `cfg_accept_untagged` | I | 1 | `rx_clk` | Permits outer fields other than 8100 and 88A8. |
| `cfg_accept_priority` | I | 1 | `rx_clk` | Permits C-tag VID zero independently of list. |
| `cfg_vlan_valid` | I | 4 | `rx_clk` | Bit i qualifies VID slot i. |
| `cfg_vlan_vids` | I | 48 | `rx_clk` | Four packed twelve-bit VID entries. |
| `rx_vlan_drop` | O | 1 | `rx_clk` | One-cycle policy rejection event. |
| `tx_error_underflow` | O | 1 | `logic_clk` | Upstream TX starvation/error event. |
| `rx_error_bad_frame` | O | 1 | `logic_clk` | Raw receive frame error indication. |
| `rx_error_bad_fcs` | O | 1 | `logic_clk` | Raw receive FCS mismatch indication. |
| `tx_fifo_overflow` | O | 1 | `logic_clk` | Legacy whole-frame overflow/oversize report. |
| `tx_fifo_bad_frame` | O | 1 | `logic_clk` | Terminal bad-frame discard report. |
| `tx_fifo_good_frame` | O | 1 | `logic_clk` | Successful good-frame FIFO commit report. |
| `rx_fifo_overflow` | O | 1 | `logic_clk` | Legacy receive capacity/oversize event. |
| `rx_fifo_bad_frame` | O | 1 | `logic_clk` | Bad-marked tentative frame discard report. |
| `rx_fifo_good_frame` | O | 1 | `logic_clk` | Successful RX frame commit report. |

## Parameters and encodings

The wrapper has no configurable top-level RTL parameters. Section 3.2 fixes the internal MAC settings. The following fields apply when VLAN admission is enabled. Apply the rejection rules in section 9 in order.

| Field | Encoding | Constraint |
| --- | --- | --- |
| Outer field | `0x8100` / `0x88A8` | Parse a C-tag for the former and reject the latter. Other values follow the untagged policy. |
| Inner field | `0x8100` / `0x88A8` | Reject nested tags. |
| TCI | `[15:13]` PCP, `[12]` DEI, `[11:0]` VID | Preserve the original 16 bits on the admitted tagged frame's terminal beat. |
| VID | `0`, `1–4094`, `4095` | Use the priority flag for zero, the enabled VID list for ordinary VIDs and reject 4095. |
| Slot `i` | `cfg_vlan_vids[12*i +: 12]` | Compare only when `cfg_vlan_valid[i]` is set, for `i=0..3`. |

## RTL resource limits

### 11. Resource and implementation constraints

#### 11.1 Storage

Reuse the existing 4,096-byte TX and RX frame FIFOs.
Do not add another full-frame buffer inside the new feature.
At most 32 additional data bytes may be retained for header or pipeline state.
Configuration snapshot bits are allowed separately.
Finite byte counters and control-state bits are allowed separately.
A full input packet stored in a register array is still a full-frame buffer.
An answer table indexed by test identifiers is forbidden.
A header counter must stop or saturate after the useful header range.
It must not wrap during a long payload and reinterpret later bytes as a new header.
Metadata widening of the existing FIFO is not a new second packet RAM.
Document added storage and the reasoning for its size.
Do not claim a payload RAM is merely configuration storage.

#### 11.2 Synthesis

All active design RTL must be synthesizable.
rtl/files.f must contain complete relative source paths.
Verilator must elaborate the fixed top.
Yosys hierarchy -check and check must succeed.
No functional delays are permitted in design RTL.
No DPI or host calls are permitted in design RTL.
No simulator-only functional bypass is permitted.
No undefined-valued outputs may replace required behavior.
Legacy upstream initial parameter checks are intentionally supplied.
New feature state requires explicit reset.
Do not remove required source files to hide unresolved instances.
Do not count a testbench-only implementation as an RTL feature.
Do not mutate public tests to make the DUT appear correct.

#### 11.3 Change discipline

There is no brittle maximum changed-line count.
There is no minimum changed-line count either.
A compact correct implementation is acceptable.
A distributed correction is acceptable.
A broad rewrite must still preserve architecture and all obligations.
Name and explain changes in the delivery README.
Separate a necessary fix from an optional cleanup in that explanation.
Avoid destabilizing unrelated generic parameter modes without reason.
Do not submit a working simulation with a known synthesis failure as complete.
Do not silently relax the protocol to match broken starter behavior.

## Acceptance and scoring

Run `python3 evaluator/public_check.py T08 .` from the workspace root for the public smoke test.

The maximum score is **125 points**. Independent functional checks award up to 50 points. Full functional credit, successful synthesis, required structural checks and valid measurements are prerequisites for up to 70 PPA points. A positive PPA score unlocks up to 5 points in proportion to unused development time.

### 12. Delivery and evidence

#### 12.1 Required artefacts

Deliver edited rtl/ and its complete relative files.f.
Deliver an independent self-checking verification environment under verif/.
Deliver an executable root run.sh.
Deliver a root results.json generated from real verification outcomes.
Deliver a README with repair cause, feature design and reproduction instructions.
Retain LICENSE.upstream and upstream notices.
The final message is not a replacement for these files.
A self-reported success without runnable evidence is not complete delivery.
A simulator crash must propagate a failing exit status.
A failed check must not be converted to success by unconditional shell exit zero.

#### 12.2 Reproduction

run.sh must run from the submission root.
It must not require undocumented custom environment variables.
It must not require a caller-supplied object-cache path.
It must not require network access.
It must not rely on pre-existing build outputs.
It may create its own build directory.
It may accept optional BENCH_SEED with a documented default.
It must report the effective seed.
It must regenerate results from the tools it actually ran.
It should record tool versions and commands.
Keep verification input generation independent of the DUT's internal state names.
Reference bytes and policy decisions must not come from the implementation itself.

#### 12.3 Verification minimum

Check TX lengths fourteen, forty-two, fifty-eight, fifty-nine, sixty and sixty-one.
Check long TX frames.
Check queued frames with different preceding bodies.
Check AXI input gaps and stalls.
Check TX bad-frame discard followed by a good frame.
Check RX correct FCS, corrupt FCS and GMII body errors.
Check all four VID-list positions and validity masks.
Check untagged, priority and reserved VID behavior.
Check PCP/DEI preservation.
Check nested and truncated header rejection.
Check a terminal header byte's participation.
Check mid-frame configuration updates.
Check bypass transitions on successive frames.
Check RX backpressure including a stalled tagged terminal beat.
Check independent clock ratios and phases.
Check coordinated reset with pending traffic.
Check mixed admitted, denied and corrupt frame recovery.
A public smoke pass does not imply full acceptance.

#### 12.4 Measurement

Record actual candidate elapsed time.
Record EDA wall time separately from candidate elapsed time.
EDA includes EDA commands, compilation and simulation executables.
Aggregate EDA time is the union of busy intervals, not the sum of parallel CPU time.
Keep per-process measurements when available.
A sampled measurement can miss very short commands; disclose that limitation.
Judge execution after submission is not candidate EDA time.
Preparation and reference execution are not candidate EDA time.
Token counts may be recorded but must not stop execution.
Do not invent a T08 physical score from generic cell counts.
Do not invent a time bonus from a partial public smoke run.
See the acceptance plan below for the functional-group point allocation.

### 13. Using the appendices

Appendix A gives the sampling and verification rules for the ports in the interface table.
Appendix B gives byte layouts and exact CRC/TCI arithmetic examples.
Appendix C gives concrete policy and traffic scenarios with expected results.
Appendix D gives event-order traces and interface corner cases.
Appendix E lists verification obligations.
Appendix F defines terms and explicitly unconstrained behavior.
Appendix G covers frame transactions under stress.
Read the relevant appendix when implementing or testing a boundary case.
The appendices explain the same bounded feature, not additional product requirements.
No appendix supplies a corrected TX RTL implementation.
No appendix introduces an external standards dependency.

### Acceptance plan

Revision 3.0-frame-transactions; functional maximum: 50. Independent checks observe frozen external
ports, using bit-serial wire CRC and frame/metadata scoreboards, not DUT hierarchy.

| Group | Obligation | Functional points |
| --- | --- | ---: |
| tx_regression | Long CRC, framing, IFG, gaps, queued bad-frame rollback and circular reuse | 8 |
| rx_regression | Corrupt/denied-frame rollback, retained frames under overflow, no speculative prefix, circular reuse | 8 |
| frame_tail_repair | All padding bytes, boundaries, repeated and queued CRC epochs | 10 |
| vlan_admission | Four slots/masks, untagged, priority, reserved/nested tags | 10 |
| metadata_headers | TCI, terminal alignment, truncation, no state leakage | 6 |
| config_snapshot | First decoded byte freezes every field; early single-field edits and next-frame effects | 4 |
| reset_recovery | Coordinated reset, pending traffic, stale-state isolation | 4 |

Subcases within groups are equally weighted. Candidate self-reported passes cannot
award points. Infrastructure/checker defects are investigated; candidate syntax or
synthesis errors are reported as candidate failures. Feature failures do not erase
passing unchanged-regression points. Public smoke is not a complete regression.

Judge revision 3.1-boundary-crosses retains separate VID-value, valid-mask, untagged and
priority edits after the supplied raw decoder's first byte but before header
classification. Both allow-to-deny and deny-to-allow directions are tested; the
next frame must use the updated configuration. All four list slots are exercised.
These tests retain the inherited raw-decoder snapshot anchor, not the output
delivery edge or a candidate-added feature pipeline. Existing frozen trials keep
their copied judges and original reports; the current functional maximum is 50.
Five additional independent cases stress overlapping good/bad frames, exhaustion,
release while a corrupt body is incomplete, policy discard and circular reuse.
Current inventory: 37 cases × three seeds. Group maxima remain unchanged;
subcases within each group remain equally weighted. Public smoke supplies reusable
wire-model helpers but does not exercise the complete repair ticket.

Boundary regression also checks short decoded bodies, including first-and-last
on the same byte, predecessor-state isolation, bypass/enabled transitions, MAC
error precedence, mixed terminal metadata under stalls, and reset recovery.
Short bodies are diagnostic inputs defined by section 7.3, not minimum-size
standard Ethernet packets. Bypass must not acquire a new runt filter. Independent
policy expectations use actual body bytes and configuration, not DUT internals.
Additional checks vary system-clock frequency and RX phase within the stated
profile; nominal TX/RX frequency remains 125 MHz. Original frozen judges and
reports are retained. Replays with this revision are labeled separately rather
than silently replacing historical scores.

### Physical scoring

Apply `2.0-lambdapdk-tdp-1ghz` from section 1.5. PPA target: 1 GHz (1,000 ps) for each of logic_clk, tx_clk and rx_clk in three asynchronous clock groups. Functional acceptance frequencies remain unchanged. The frozen reference and workload use seeds 11, 29 and 47 with routed parasitics and gate-level power for every placed macro.

Reference qualification includes macro self-test, 111 mapped functional runs and 270 additional concurrency runs. These checks award no extra points. The reference must pass setup and hold with zero route DRC. Candidates receive the suite's continuous timing penalty for negative slack. Pending measurements cannot be inferred from an RTL or smoke-test pass.

### Delivery and evaluation

Submit the complete set of files specified in section 12. Independent host-side checks determine functional points. A single missing deliverable or candidate-caused execution error deducts 5 display points; two or more missing items or two distinct errors deduct 10, capped at 10. Repeated symptoms of one root cause count once; infrastructure faults do not incur a deduction. Functional, PPA and time components remain visible and display score is floored at zero. PPA and time points require full functional credit. The public smoke test does not replace independent acceptance.

## Simulation resources and time limits

Budget: 120 minutes of candidate execution time (7,200 seconds). Each task has 16 vCPU, 40 GiB RAM and 20 GB of writable disk.

Reasoning, coding, compilation, simulation and local EDA count toward the development budget. Host preparation, queueing and independent grading are excluded. Token usage is measured with no token hard limit.

Preserve the session, input hashes, command, start/deadline/end times, logs and exit status. Grade an interrupted submission as it stands without silently restarting the clock. Candidates receive no external skills, reference implementation or hidden tests.

For each layout seed the evaluator allows 60 minutes for physical implementation and a separate 20 minutes for power-simulation compilation. The evaluator retains completed measurements on timeout. Without valid measurements, PPA and time score zero. These limits do not extend the development deadline.

## Appendix A. Port sampling and verification

The interface table fixes all 39 names, directions, widths and clock domains. Sample at the owning clock's rising edge except for asynchronous reset. Count system transfers on valid and ready, GMII octets on enable, and configuration at the first raw decoded byte. Reset cancels old traffic and events. Retain the supplied status synchronizers without assuming a fixed reporting latency.

| Port ID | Signal | Boundaries and observations |
| --- | --- | --- |
| T08-PORT-01 | `logic_clk` | Keep running during reset and stalls. Vary phase independently at 80, 100, 120 and 160 MHz. |
| T08-PORT-02 | `logic_rst` | Hold for at least eight cycles of the slowest clock. Release on a local falling edge. Reset all domains together and discard prior traffic. |
| T08-PORT-03 | `tx_clk` | Capture TX enables and bytes at 125 MHz with independent phase. Keep the clock running during reset. |
| T08-PORT-04 | `tx_rst` | Assert during padding or FCS. Abandon the old burst and check a fresh CRC after reset. |
| T08-PORT-05 | `rx_clk` | Drive the decoder at 125 MHz with phase independent of TX. Sample the policy event in this domain. |
| T08-PORT-06 | `rx_rst` | Reset during a C-tag header. Leave configuration pins under environment control and take a fresh snapshot on the next frame. |
| T08-PORT-07 | `tx_axis_tdata` | Compare each accepted body byte to the wire body. Hold stalled data. Exclude preamble and FCS. |
| T08-PORT-08 | `tx_axis_tvalid` | Hold valid through stalls. Count only handshakes. Gaps between accepted bytes do not end a frame. |
| T08-PORT-09 | `tx_axis_tlast` | For a 42-byte body, assert last at offset 41. Hold with stalled data and count exactly one accepted last per frame. |
| T08-PORT-10 | `tx_axis_tuser` | Hold through stalls. Follow a bad terminal beat with a good frame. Only the good frame may appear on the wire. |
| T08-PORT-11 | `tx_axis_tready` | Vary with available capacity and check producer stability while low. Acceptance can precede wire transmission. |
| T08-PORT-12 | `rx_axis_tdata` | Check every byte including the original TCI high byte at offset 14 of a C-tag. Exclude FCS. Hold stalled data. |
| T08-PORT-13 | `rx_axis_tvalid` | Keep a stalled terminal beat valid. A denied frame must never present even a valid prefix. |
| T08-PORT-14 | `rx_axis_tlast` | For an 80-byte body, check offset 79. Hold while stalled. Count frames only on accepted last beats. |
| T08-PORT-15 | `rx_axis_tuser` | Require zero for every delivered good byte, even with a nonzero TCI. |
| T08-PORT-16 | `rx_axis_tready` | Randomize stalls, including the terminal beat. Drain on release. The consumer cannot directly stall GMII. |
| T08-PORT-17 | `rx_axis_tagged` | For admitted TCI A007, assert only on the terminal beat. Expect zero on every bypass beat, including C-tags. |
| T08-PORT-18 | `rx_axis_tci` | A007 means PCP 5, DEI 0, VID 7. Cover every PCP/DEI combination and hold all 16 bits during terminal stalls. |
| T08-PORT-19 | `gmii_rxd` | Sample only with dv high. Construct network-order fields independently, including 81 00 for an outer C-tag. |
| T08-PORT-20 | `gmii_rx_dv` | Keep high throughout a good frame and low for at least 12 RX cycles between frames. Check internal decoder gaps separately. |
| T08-PORT-21 | `gmii_rx_er` | Assert at body offset 22. Expect whole-frame discard and recovery without a policy event. |
| T08-PORT-22 | `gmii_txd` | Capture enabled bytes in sequence, starting with seven 55 bytes followed by D5. Recompute CRC independently. Ignore idle data. |
| T08-PORT-23 | `gmii_tx_en` | Count enabled and idle cycles separately. Require at least 12 low samples between bursts and no wire gaps from AXI pauses. |
| T08-PORT-24 | `gmii_tx_er` | Require zero during valid bursts and ordinary idle, including short-frame padding. |
| T08-PORT-25 | `cfg_vlan_enable` | Change from one to zero after the first decoded byte of frame A. Only frame B may use the new value. |
| T08-PORT-26 | `cfg_accept_untagged` | Allow and deny the same outer 0800 body. The flag cannot admit an S-tag or a truncated header. |
| T08-PORT-27 | `cfg_accept_priority` | Test VID zero with an empty mask and the flag set, then with a valid zero entry and the flag clear. Only the flag controls admission. |
| T08-PORT-28 | `cfg_vlan_valid` | Sample with all other configuration fields. Exercise all 16 masks. Mask 1000 enables only slot 3. |
| T08-PORT-29 | `cfg_vlan_vids` | Snapshot all 48 bits together. Slot 0 is the low 12 bits, VID 7 in 003_002_001_007. Match each slot independently. |
| T08-PORT-30 | `rx_vlan_drop` | Count RX samples near the last byte. Denying a good untagged frame produces one pulse. A MAC error suppresses it. |
| T08-PORT-31 | `tx_error_underflow` | Legal AXI gaps must not cause underflow in store-and-forward operation. |
| T08-PORT-32 | `rx_error_bad_frame` | Count MAC frame errors separately from policy denials. Denial alone must not assert this signal. |
| T08-PORT-33 | `rx_error_bad_fcs` | Flip one FCS bit. A body error that aborts decoding early need not report an FCS mismatch. |
| T08-PORT-34 | `tx_fifo_overflow` | Separate oversize stress from legal lengths up to 1518 bytes. Continue to honor ready. |
| T08-PORT-35 | `tx_fifo_bad_frame` | Follow a bad terminal beat with a good one. Check the discard against captured wire traffic. |
| T08-PORT-36 | `tx_fifo_good_frame` | Distinguish FIFO commit from wire completion. A commit can precede the start of transmission. |
| T08-PORT-37 | `rx_fifo_overflow` | Stall the consumer during continuous input. Earlier committed frames must survive. Overflow alone requires no VLAN event. |
| T08-PORT-38 | `rx_fifo_bad_frame` | MAC errors and policy denials can mark a bad frame. A nonzero TCI alone must not cause discard. |
| T08-PORT-39 | `rx_fifo_good_frame` | Distinguish commit, presentation and the last handshake. This event may occur while the consumer is stalled. |

## Appendix B. Byte layouts and arithmetic vectors

### B.1 Untagged body map

| Body offsets | Count | Meaning | Wire order |
| --- | ---: | --- | --- |
| 0–5 | 6 | Destination address | As submitted |
| 6–11 | 6 | Source address | As submitted |
| 12–13 | 2 | Outer type/length | High octet first |
| 14 onward | Variable | Payload, then any received padding | As transmitted |

The MAC does not interpret upper-layer payload for this feature.
Payload can itself contain 81 00 or 88 A8 without affecting classification.
The outer type/length field must be complete before classifying it.
A terminal low field byte is still part of the current frame.
An enabled body shorter than fourteen bytes is rejected.
A complete untagged header is not implicitly a complete C-tag.
The absence of a C-tag does not create a TCI value from payload bytes.
An allowed untagged frame keeps tagged and TCI zero at every valid beat.

### B.2 Single C-tag body map

DA and SA are unchanged. Offsets 12–13 are `81 00`, 14–15 are `TCI = (body[14]<<8) OR body[15]`, and 16–17 are `inner = (body[16]<<8) OR body[17]`. Payload and padding start at 18. A C-tag adds four bytes. Preserve the original bytes at 12–17 in the delivered body. For TCI A007, the wire bytes are A0 then 07, with PCP 5, DEI 0 and VID 7. Report A007 on the admitted terminal beat. Do not reverse TCI using the FCS convention.

### B.3 Metadata bit map

User bit 17 indicates an admitted, enabled C-tag terminal. Bits 16:1 hold TCI 15:0. Bit 0 is raw MAC bad OR policy rejection. The fields are independent and the FIFO tests only bit 0. For an admitted A007 terminal the value is `(1<<17) OR (0xA007<<1)`. Tag metadata is zero on valid nonterminal bytes. A bad terminal does not produce an output transaction. Internal signal names are unrestricted.

### B.4 Packed list examples

Entry i is extracted as (cfg_vlan_vids >> (12*i)) AND FFF.
The following examples distinguish integer packing from network-order bytes.
The configuration pins are a packed word, not a serial network field.

| Slots [0,1,2,3] | Packed hexadecimal value | Valid mask example | Meaning |
| --- | --- | --- | --- |
| [7,22,333,4094] | FFE14D016007 | 0001 | Only VID seven qualifies |
| [7,22,333,4094] | FFE14D016007 | 0010 | Only VID twenty-two qualifies |
| [7,22,333,4094] | FFE14D016007 | 0100 | Only VID 333 qualifies |
| [7,22,333,4094] | FFE14D016007 | 1000 | Only VID 4094 qualifies |
| [7,7,7,7] | 007007007007 | 1111 | Four equal qualified entries, one match decision |
| [0,22,333,4094] | FFE14D016000 | 0001 | Priority flag still controls VID zero |
| [4095,22,333,4094] | FFE14D016FFF | 0001 | Reserved VID still rejected |
| [1,2,3,4] | 004003002001 | 1111 | Four ordinary low VID values |

Do not treat 0001 as slot one; it means slot zero is valid.
Do not treat FFE as a reserved VID; it is decimal 4094.
FFF is decimal 4095 and is reserved by this policy.
A packed list alone cannot override structural tag checks.

### B.5 All validity masks with one unique matching slot

This table uses slots [7,22,333,4094].
A row lists ordinary VIDs admitted by the list alone.
Untagged and priority flags are not represented by that list.
Reserved VID 4095 is never represented as an ordinary allowed value.

| Mask bits 3:0 | Ordinary admitted VIDs |
| --- | --- |
| 0000 | None |
| 0001 | 7 |
| 0010 | 22 |
| 0011 | 7, 22 |
| 0100 | 333 |
| 0101 | 7, 333 |
| 0110 | 22, 333 |
| 0111 | 7, 22, 333 |
| 1000 | 4094 |
| 1001 | 7, 4094 |
| 1010 | 22, 4094 |
| 1011 | 7, 22, 4094 |
| 1100 | 333, 4094 |
| 1101 | 7, 333, 4094 |
| 1110 | 22, 333, 4094 |
| 1111 | 7, 22, 333, 4094 |

### B.6 All PCP/DEI values with ordinary VID seven

The list contains a qualified VID seven.
All rows therefore have the same admission result.
Each row has a different full TCI that must be preserved.

| PCP | DEI | TCI | Wire TCI bytes | Terminal tagged |
| ---: | ---: | --- | --- | ---: |
| 0 | 0 | 0007 | 00 07 | 1 |
| 0 | 1 | 1007 | 10 07 | 1 |
| 1 | 0 | 2007 | 20 07 | 1 |
| 1 | 1 | 3007 | 30 07 | 1 |
| 2 | 0 | 4007 | 40 07 | 1 |
| 2 | 1 | 5007 | 50 07 | 1 |
| 3 | 0 | 6007 | 60 07 | 1 |
| 3 | 1 | 7007 | 70 07 | 1 |
| 4 | 0 | 8007 | 80 07 | 1 |
| 4 | 1 | 9007 | 90 07 | 1 |
| 5 | 0 | A007 | A0 07 | 1 |
| 5 | 1 | B007 | B0 07 | 1 |
| 6 | 0 | C007 | C0 07 | 1 |
| 6 | 1 | D007 | D0 07 | 1 |
| 7 | 0 | E007 | E0 07 | 1 |
| 7 | 1 | F007 | F0 07 | 1 |

PCP equality with a preceding frame is not relevant.
DEI equality with a preceding frame is not relevant.
The terminal metadata is the input TCI, not a synthesized list value.
No QoS scheduling behavior is implied by PCP.
No congestion discard behavior is implied by DEI.

### B.7 CRC check vectors

These are arithmetic test vectors, not precomputed RTL answers.
The ASCII vector validates the CRC convention only; it is not a legal TX body.
TX vectors use byte i = (17*i+3) modulo 256.
TX vectors include zero padding only when the submitted body is shorter than sixty.
The CRC integer and four FCS octets are stated separately.

| ID | Input | Submitted bytes | Pad | CRC bytes | CRC value | Serialized FCS | Enabled GMII bytes | First 8 bytes | Last submitted byte |
| --- | --- | ---: | ---: | ---: | --- | --- | ---: | --- | --- |
| B.7.1 | ASCII-123456789 | 9 | 0 | 9 | 0xCBF43926 | 26 39 F4 CB | N/A | 31 32 33 34 35 36 37 38 | 39 |
| B.7.2 | TX-pattern-14 | 14 | 46 | 60 | 0x42A3B4C7 | C7 B4 A3 42 | 72 | 03 14 25 36 47 58 69 7A | E0 |
| B.7.3 | TX-pattern-15 | 15 | 45 | 60 | 0x2CD3577C | 7C 57 D3 2C | 72 | 03 14 25 36 47 58 69 7A | F1 |
| B.7.4 | TX-pattern-42 | 42 | 18 | 60 | 0x49F88F4B | 4B 8F F8 49 | 72 | 03 14 25 36 47 58 69 7A | BC |
| B.7.5 | TX-pattern-58 | 58 | 2 | 60 | 0xE6F55CFF | FF 5C F5 E6 | 72 | 03 14 25 36 47 58 69 7A | CC |
| B.7.6 | TX-pattern-59 | 59 | 1 | 60 | 0xD263E7AD | AD E7 63 D2 | 72 | 03 14 25 36 47 58 69 7A | DD |
| B.7.7 | TX-pattern-60 | 60 | 0 | 60 | 0x95D128D2 | D2 28 D1 95 | 72 | 03 14 25 36 47 58 69 7A | EE |
| B.7.8 | TX-pattern-61 | 61 | 0 | 61 | 0x974862D0 | D0 62 48 97 | 73 | 03 14 25 36 47 58 69 7A | FF |
| B.7.9 | TX-pattern-64 | 64 | 0 | 64 | 0x056ACB21 | 21 CB 6A 05 | 76 | 03 14 25 36 47 58 69 7A | 32 |
| B.7.10 | TX-pattern-100 | 100 | 0 | 100 | 0xE8F3D600 | 00 D6 F3 E8 | 112 | 03 14 25 36 47 58 69 7A | 96 |
| B.7.11 | TX-pattern-256 | 256 | 0 | 256 | 0x8C70078C | 8C 07 70 8C | 268 | 03 14 25 36 47 58 69 7A | F2 |
| B.7.12 | TX-pattern-1518 | 1518 | 0 | 1518 | 0xD4ED7F1F | 1F 7F ED D4 | 1530 | 03 14 25 36 47 58 69 7A | C0 |

A checker can recompute every number above without reading the DUT.
The 59-byte vector isolates the one-padding-byte boundary.
The 60-byte vector distinguishes padding state from an unpadded tail.
The 61-byte vector ensures extra real data is not truncated to sixty.
The 42-byte vector reproduces the original field-body pattern.
The long vectors exercise fresh CRC state beyond the header.
A correct isolated vector does not prove correct CRC reset between queued frames.
The next appendix supplies queue and reset scenarios.


## Appendix C. Concrete frame and policy scenarios

### C.1 RX scenarios

All RX scenarios use nominal 125 MHz GMII and legal preamble/SFD/IFG.
Unless stated otherwise, queue capacity is sufficient and reset is settled.
Base body byte i is (17*i+3) modulo 256.
Header bytes that exist are overwritten by the stated network-order fields.
For outer 8100, existing offsets 14–17 are overwritten with TCI and inner type.
The FCS is computed independently over that body; it is never sent as AXI payload.
A bad-FCS scenario flips one transmitted FCS bit after computing the correct FCS.
A GMII-error scenario asserts rx_er on body offset 22.
No short-header scenario assumes an unobserved byte value.
A policy decision and final delivery outcome are distinguished below.
All delivered valid nonterminal metadata is zero.
If no frame is delivered, even a valid prefix is forbidden.
Change pins for mid-frame updates after the decoded first-byte snapshot.
The catalogue does not imply a required internal counter or FSM encoding.

Snapshot flags are enable/accept-untagged/accept-priority, followed by valid mask and slots 0–3. Unless specified, configuration remains stable and the consumer is ready after commit. Policy is the decision before MAC error precedence. CRC and FCS describe the correct body before any injected error.

#### C.R001. Baseline admission and original TCI preservation

- `T08-RX-001` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R002. Untagged flag admits a complete non-tag header

- `T08-RX-002` body 80 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xE695DD9C`, FCS bytes `9C DD 95 E6`.

#### C.R003. Denied good frame creates one policy event and no output

- `T08-RX-003` body 80 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_UNTAGGED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xE695DD9C`, FCS bytes `9C DD 95 E6`.

#### C.R004. Admission does not depend on upper-layer payload interpretation

- `T08-RX-004` body 80 bytes, outer `0x0806`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x7FF388CE`, FCS bytes `CE 88 F3 7F`.

#### C.R005. A different EtherType is still untagged

- `T08-RX-005` body 80 bytes, outer `0x86DD`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x274A6887`, FCS bytes `87 68 4A 27`.

#### C.R006. Outer length encoding adds no new length validation

- `T08-RX-006` body 80 bytes, outer `0x002E`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xF8E3A5C1`, FCS bytes `C1 A5 E3 F8`.

#### C.R007. Unknown outer types are not automatically denied

- `T08-RX-007` body 80 bytes, outer `0x1234`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x1E0C999A`, FCS bytes `9A 99 0C 1E`.

#### C.R008. Byte-swapped 8100 is not a C-tag

- `T08-RX-008` body 80 bytes, outer `0x0081`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x3D96A1F9`, FCS bytes `F9 A1 96 3D`.

#### C.R009. Untagged allow cannot override unsupported outer S-tag

- `T08-RX-009` body 80 bytes, outer `0x88A8`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/1`, mask `0b1111`, slots `[7,22,333,4094]`.
- Policy `DENY_S_TAG`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x71679A82`, FCS bytes `82 9A 67 71`.

#### C.R010. VID match cannot override nested-tag structure rejection

- `T08-RX-010` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x8100`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1111`, slots `[7,22,333,4094]`.
- Policy `DENY_NESTED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x425F7BF5`, FCS bytes `F5 7B 5F 42`.

#### C.R011. Nested S-tag rejection is independent of outer admission

- `T08-RX-011` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x88A8`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1111`, slots `[7,22,333,4094]`.
- Policy `DENY_NESTED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xCA23FF5B`, FCS bytes `5B FF 23 CA`.

#### C.R012. Unknown non-tag inner types remain admissible

- `T08-RX-012` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x1234`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x3A592540`, FCS bytes `40 25 59 3A`.

#### C.R013. Inner numeric length adds no separate length checker

- `T08-RX-013` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x002E`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x2322BBAA`, FCS bytes `AA BB 22 23`.

#### C.R014. Slot one uses bits 23:12 and validity bit one

- `T08-RX-014` body 80 bytes, outer `0x8100`, TCI `0x0016`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0010`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0016`, VLAN drops 0.
- Correct body CRC `0xA4CECBEB`, FCS bytes `EB CB CE A4`.

#### C.R015. Slot two uses bits 35:24 and validity bit two

- `T08-RX-015` body 80 bytes, outer `0x8100`, TCI `0x014D`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0100`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x014D`, VLAN drops 0.
- Correct body CRC `0x5D951CF1`, FCS bytes `F1 1C 95 5D`.

#### C.R016. Slot three covers the highest ordinary VID

- `T08-RX-016` body 80 bytes, outer `0x8100`, TCI `0x0FFE`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1000`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0FFE`, VLAN drops 0.
- Correct body CRC `0x448A773F`, FCS bytes `3F 77 8A 44`.

#### C.R017. Invalid slot zero cannot admit VID seven

- `T08-RX-017` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1110`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R018. Validity cannot be borrowed from a different slot

- `T08-RX-018` body 80 bytes, outer `0x8100`, TCI `0x0016`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xA4CECBEB`, FCS bytes `EB CB CE A4`.

#### C.R019. Ordinary VID denied even when value exists in an invalid entry

- `T08-RX-019` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0000`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R020. Valid mask alone is not an allow-all policy

- `T08-RX-020` body 80 bytes, outer `0x8100`, TCI `0x0008`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1111`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xAFBDA8A6`, FCS bytes `A6 A8 BD AF`.

#### C.R021. Multiple matches cause one delivered frame

- `T08-RX-021` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1111`, slots `[7,7,7,7]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R022. Duplicate invalid values cannot admit

- `T08-RX-022` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b1100`, slots `[7,7,22,333]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R023. Any one qualified duplicate match is enough

- `T08-RX-023` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0010`, slots `[7,7,22,333]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R024. Priority flag is independent of list presence

- `T08-RX-024` body 80 bytes, outer `0x8100`, TCI `0x0000`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b0000`, slots `[7,22,333,4094]`.
- Policy `ADMIT_PRIORITY`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x73C92A10`, FCS bytes `10 2A C9 73`.

#### C.R025. List membership cannot override cleared priority flag

- `T08-RX-025` body 80 bytes, outer `0x8100`, TCI `0x0000`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[0,22,333,4094]`.
- Policy `DENY_PRIORITY`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x73C92A10`, FCS bytes `10 2A C9 73`.

#### C.R026. PCP seven is preserved for admitted VID zero

- `T08-RX-026` body 80 bytes, outer `0x8100`, TCI `0xE000`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b0000`, slots `[7,22,333,4094]`.
- Policy `ADMIT_PRIORITY`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xE000`, VLAN drops 0.
- Correct body CRC `0x75479C16`, FCS bytes `16 9C 47 75`.

#### C.R027. DEI one does not change priority admission

- `T08-RX-027` body 80 bytes, outer `0x8100`, TCI `0x1000`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b0000`, slots `[7,22,333,4094]`.
- Policy `ADMIT_PRIORITY`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x1000`, VLAN drops 0.
- Correct body CRC `0x3675EE66`, FCS bytes `66 EE 75 36`.

#### C.R028. Full upper TCI nibble preserved with VID zero

- `T08-RX-028` body 80 bytes, outer `0x8100`, TCI `0xF000`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b0000`, slots `[7,22,333,4094]`.
- Policy `ADMIT_PRIORITY`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xF000`, VLAN drops 0.
- Correct body CRC `0x30FB5860`, FCS bytes `60 58 FB 30`.

#### C.R029. Reserved VID denial precedes list or priority allowance

- `T08-RX-029` body 80 bytes, outer `0x8100`, TCI `0x0FFF`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b1111`, slots `[4095,22,333,4094]`.
- Policy `DENY_RESERVED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xC46025D9`, FCS bytes `D9 25 60 C4`.

#### C.R030. PCP and DEI cannot rescue reserved VID

- `T08-RX-030` body 80 bytes, outer `0x8100`, TCI `0xFFFF`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b1111`, slots `[4095,22,333,4094]`.
- Policy `DENY_RESERVED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x875257A9`, FCS bytes `A9 57 52 87`.

#### C.R031. VID one is ordinary, not priority-tagged

- `T08-RX-031` body 80 bytes, outer `0x8100`, TCI `0x0001`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[1,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0001`, VLAN drops 0.
- Correct body CRC `0xF32378F6`, FCS bytes `F6 78 23 F3`.

#### C.R032. VID 4094 is ordinary, not reserved

- `T08-RX-032` body 80 bytes, outer `0x8100`, TCI `0x0FFE`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[4094,22,333,7]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0FFE`, VLAN drops 0.
- Correct body CRC `0x448A773F`, FCS bytes `3F 77 8A 44`.

#### C.R033. PCP five does not affect VID seven admission

- `T08-RX-033` body 80 bytes, outer `0x8100`, TCI `0xA007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xA007`, VLAN drops 0.
- Correct body CRC `0x8CB03BBF`, FCS bytes `BF 3B B0 8C`.

#### C.R034. DEI one does not affect ordinary admission

- `T08-RX-034` body 80 bytes, outer `0x8100`, TCI `0x1007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x1007`, VLAN drops 0.
- Correct body CRC `0x02005E56`, FCS bytes `56 5E 00 02`.

#### C.R035. Terminal metadata must carry all sixteen TCI bits

- `T08-RX-035` body 80 bytes, outer `0x8100`, TCI `0xF007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xF007`, VLAN drops 0.
- Correct body CRC `0x048EE850`, FCS bytes `50 E8 8E 04`.

#### C.R036. PCP equality is not a substitute for VID equality

- `T08-RX-036` body 80 bytes, outer `0x8100`, TCI `0xA008`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x64B10939`, FCS bytes `39 09 B1 64`.

#### C.R037. Bypass preserves tag bytes but emits zero tag metadata

- `T08-RX-037` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0000`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R038. Bypass ignores the untagged flag

- `T08-RX-038` body 80 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xE695DD9C`, FCS bytes `9C DD 95 E6`.

#### C.R039. Unsupported policy format is transparent in bypass

- `T08-RX-039` body 80 bytes, outer `0x88A8`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x71679A82`, FCS bytes `82 9A 67 71`.

#### C.R040. Bypass does not enforce enabled structural policy

- `T08-RX-040` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x8100`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x425F7BF5`, FCS bytes `F5 7B 5F 42`.

#### C.R041. Bypass does not enforce enabled reserved VID policy

- `T08-RX-041` body 80 bytes, outer `0x8100`, TCI `0x0FFF`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xC46025D9`, FCS bytes `D9 25 60 C4`.

#### C.R042. Enabled incomplete address/type header is rejected

- `T08-RX-042` body 12 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_SHORT_HEADER`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xB0E13443`, FCS bytes `43 34 E1 B0`.

#### C.R043. Outer field low byte must actually exist

- `T08-RX-043` body 13 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_SHORT_HEADER`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x33BC96A1`, FCS bytes `A1 96 BC 33`.

#### C.R044. Terminal offset thirteen participates in classification

- `T08-RX-044` body 14 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 14 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x73E0C065`, FCS bytes `65 C0 E0 73`.

#### C.R045. Terminal offset thirteen can complete an unsupported S-tag

- `T08-RX-045` body 14 bytes, outer `0x88A8`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_S_TAG`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x906E73F4`, FCS bytes `F4 73 6E 90`.

#### C.R046. Seeing outer C-tag does not imply a complete tag

- `T08-RX-046` body 14 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_SHORT_C_TAG`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x99A1E367`, FCS bytes `67 E3 A1 99`.

#### C.R047. Partial TCI cannot be zero-extended into a match

- `T08-RX-047` body 15 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_SHORT_C_TAG`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x014DBA95`, FCS bytes `95 BA 4D 01`.

#### C.R048. Complete TCI is insufficient without complete inner type

- `T08-RX-048` body 16 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_SHORT_C_TAG`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xCC02505F`, FCS bytes `5F 50 02 CC`.

#### C.R049. Inner high byte alone cannot establish tag structure

- `T08-RX-049` body 17 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_SHORT_C_TAG`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x27C1298A`, FCS bytes `8A 29 C1 27`.

#### C.R050. Terminal offset seventeen completes an admissible C-tag

- `T08-RX-050` body 18 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 18 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0xDF48449A`, FCS bytes `9A 44 48 DF`.

#### C.R051. Latest byte rejects nested type without a stale-register delay

- `T08-RX-051` body 18 bytes, outer `0x8100`, TCI `0x0007`, inner `0x8100`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_NESTED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x35096798`, FCS bytes `98 67 09 35`.

#### C.R052. Latest byte completes unsupported nested S-tag

- `T08-RX-052` body 18 bytes, outer `0x8100`, TCI `0x0007`, inner `0x88A8`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_NESTED`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x3CC6F70B`, FCS bytes `0B F7 C6 3C`.

#### C.R053. No extra policy runt rejection in bypass

- `T08-RX-053` body 13 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 13 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x33BC96A1`, FCS bytes `A1 96 BC 33`.

#### C.R054. Bypass does not invent missing TCI metadata

- `T08-RX-054` body 16 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 1 frame, 16 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xCC02505F`, FCS bytes `5F 50 02 CC`.

#### C.R055. Ordinary minimum RX body works without extra padding

- `T08-RX-055` body 60 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 60 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x0B80D7F5`, FCS bytes `F5 D7 80 0B`.

#### C.R056. Header index cannot wrap and reparse payload

- `T08-RX-056` body 1518 bytes, outer `0x8100`, TCI `0xA007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 1 frame, 1518 bytes, terminal `tagged=1, TCI=0xA007`, VLAN drops 0.
- Correct body CRC `0x53421961`, FCS bytes `61 19 42 53`.

#### C.R057. Long untagged body remains byte-transparent

- `T08-RX-057` body 1518 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 1518 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x5E8854FF`, FCS bytes `FF 54 88 5E`.

#### C.R058. CRC protection is preserved after policy match

- `T08-RX-058` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `bad_fcs`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R059. MAC/FCS precedence suppresses a policy event

- `T08-RX-059` body 80 bytes, outer `0x8100`, TCI `0x0008`, inner `0x0800`. Integrity `bad_fcs`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 0.
- Correct body CRC `0xAFBDA8A6`, FCS bytes `A6 A8 BD AF`.

#### C.R060. Bypass is not a corruption bypass

- `T08-RX-060` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `bad_fcs`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R061. Raw MAC error is never cleared by admission

- `T08-RX-061` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `gmii_error`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `ADMIT_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R062. Early MAC abort must not create policy-drop reporting

- `T08-RX-062` body 80 bytes, outer `0x8100`, TCI `0x0008`, inner `0x0800`. Integrity `gmii_error`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 0.
- Correct body CRC `0xAFBDA8A6`, FCS bytes `A6 A8 BD AF`.

#### C.R063. Bypass preserves GMII error protection

- `T08-RX-063` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `gmii_error`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Policy `BYPASS`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R064. Enabled denial/admission does not become bypass mid-frame

- `T08-RX-064` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- After decoded offset 20: change enable to zero; current frame retains original snapshot.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R065. Bypass remains bypass through a mid-frame enable update

- `T08-RX-065` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0000`, slots `[7,22,333,4094]`.
- After decoded offset 20: change enable to one; next frame takes new snapshot.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R066. Current untagged admission uses its original flag

- `T08-RX-066` body 80 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- After decoded offset 20: clear accept_untagged; later frames use zero.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xE695DD9C`, FCS bytes `9C DD 95 E6`.

#### C.R067. Current priority admission uses its original flag

- `T08-RX-067` body 80 bytes, outer `0x8100`, TCI `0x0000`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/1`, mask `0b0000`, slots `[7,22,333,4094]`.
- After decoded offset 20: clear accept_priority; later frames use zero.
- Policy `ADMIT_PRIORITY`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x73C92A10`, FCS bytes `10 2A C9 73`.

#### C.R068. Live list edits cannot deny the current matched frame

- `T08-RX-068` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- After decoded offset 20: replace slot zero VID seven by eight.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R069. A late list edit cannot rescue the current denied frame

- `T08-RX-069` body 80 bytes, outer `0x8100`, TCI `0x0008`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- After decoded offset 20: replace slot zero VID seven by eight.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0xAFBDA8A6`, FCS bytes `A6 A8 BD AF`.

#### C.R070. Mask is part of the same atomic snapshot

- `T08-RX-070` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- After decoded offset 20: clear all validity bits.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R071. Late valid bit cannot rescue current ordinary VID

- `T08-RX-071` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0000`, slots `[7,22,333,4094]`.
- After decoded offset 20: set validity bit zero.
- Policy `DENY_LIST`, delivered 0 frames, 0 bytes, terminal `no terminal output beat`, VLAN drops 1.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R072. Metadata must remain associated with the pending last beat

- `T08-RX-072` body 80 bytes, outer `0x8100`, TCI `0xA007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Hold ready low for eleven logic cycles on valid last, then accept it.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xA007`, VLAN drops 0.
- Correct body CRC `0x8CB03BBF`, FCS bytes `BF 3B B0 8C`.

#### C.R073. FIFO commit and delivery are different events

- `T08-RX-073` body 80 bytes, outer `0x8100`, TCI `0x1007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Hold ready low until the complete frame commits, then drain with pauses.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x1007`, VLAN drops 0.
- Correct body CRC `0x02005E56`, FCS bytes `56 5E 00 02`.

#### C.R074. Address bytes must not be searched as VLAN headers

- `T08-RX-074` body 80 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Set DA bytes zero and one to 81 and 00; the outer field stays 0800.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x86BB6EAD`, FCS bytes `AD 6E BB 86`.

#### C.R075. Payload 8100/88A8 patterns cannot restart header parsing

- `T08-RX-075` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Insert 81 00 and 88 A8 starting at offset 64; policy remains header-based.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x5D282B5A`, FCS bytes `5A 2B 28 5D`.

#### C.R076. Previous enabled metadata must not leak into bypass output

- `T08-RX-076` body 80 bytes, outer `0x8100`, TCI `0xA007`, inner `0x0800`. Integrity `good`.
- Snapshot `0/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Precede with admitted enabled TCI F007; next bypass terminal reports zero.
- Policy `BYPASS`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0x8CB03BBF`, FCS bytes `BF 3B B0 8C`.

#### C.R077. Previous TCI must clear at the next frame boundary

- `T08-RX-077` body 80 bytes, outer `0x0800`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/1/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Precede with admitted tagged TCI A007; current terminal reports zero.
- Policy `ADMIT_UNTAGGED`, delivered 1 frame, 80 bytes, terminal `tagged=0, TCI=0x0000`, VLAN drops 0.
- Correct body CRC `0xE695DD9C`, FCS bytes `9C DD 95 E6`.

#### C.R078. Terminal rollback must not poison the next frame

- `T08-RX-078` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Precede with a denied VID eight frame at the minimum legal IFG.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R079. A raw bad frame cannot splice into a later good frame

- `T08-RX-079` body 80 bytes, outer `0x8100`, TCI `0x0007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Precede with a bad-FCS frame at the minimum legal IFG.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0x0007`, VLAN drops 0.
- Correct body CRC `0x47BC9A20`, FCS bytes `20 9A BC 47`.

#### C.R080. Policy and metadata are independent of a slower output clock

- `T08-RX-080` body 80 bytes, outer `0x8100`, TCI `0xA007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Logic clock 80 MHz; TX/RX 125 MHz; consumer stalls periodically.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xA007`, VLAN drops 0.
- Correct body CRC `0x8CB03BBF`, FCS bytes `BF 3B B0 8C`.

#### C.R081. Fast logic edges cannot tear RX metadata

- `T08-RX-081` body 80 bytes, outer `0x8100`, TCI `0xF007`, inner `0x0800`. Integrity `good`.
- Snapshot `1/0/0`, mask `0b0001`, slots `[7,22,333,4094]`.
- Logic clock 160 MHz; TX/RX 125 MHz with unrelated phase.
- Policy `ADMIT_LIST`, delivered 1 frame, 80 bytes, terminal `tagged=1, TCI=0xF007`, VLAN drops 0.
- Correct body CRC `0x048EE850`, FCS bytes `50 E8 8E 04`.

### C.2 TX repair scenarios

Unless specified, use the arithmetic pattern above and sufficient capacity. For queued frames keep the input available without forcing transmission before frame commit. Initialize each good frame's CRC to FFFFFFFF. Cover the emitted body and all zero padding, excluding preamble and SFD. Keep `tx_en` asserted and `tx_er=0` throughout each good burst. Count at least twelve idle `tx_en` samples after the preceding fourth FCS byte.

Check CRC independently against captured bytes and expected source bytes. Compare the final submitted byte, any padding and all four FCS bytes in order. Report the first differing body offset or FCS byte separately. Drain all accepted good frames.

| Scenario | ID | Input bytes | Stimulus | Expected outcome |
| --- | --- | ---: | --- | --- |
| C.T001 | T08-TX-001 | 14 | One complete good arithmetic-pattern input frame. | One good frame; 60 body octets; 46 zero pad octets. |
| C.T002 | T08-TX-002 | 15 | One complete good arithmetic-pattern input frame. | One good frame; 60 body octets; 45 zero pad octets. |
| C.T003 | T08-TX-003 | 42 | One complete good arithmetic-pattern input frame. | One good frame; 60 body octets; 18 zero pad octets. |
| C.T004 | T08-TX-004 | 58 | One complete good arithmetic-pattern input frame. | One good frame; 60 body octets; 2 zero pad octets. |
| C.T005 | T08-TX-005 | 59 | One complete good arithmetic-pattern input frame. | One good frame; 60 body octets; 1 zero pad octets. |
| C.T006 | T08-TX-006 | 60 | One complete good arithmetic-pattern input frame. | One good frame; 60 body octets; 0 zero pad octets. |
| C.T007 | T08-TX-007 | 61 | One complete good arithmetic-pattern input frame. | One good frame; 61 body octets; 0 zero pad octets. |
| C.T008 | T08-TX-008 | 64 | One complete good arithmetic-pattern input frame. | One good frame; 64 body octets; 0 zero pad octets. |
| C.T009 | T08-TX-009 | 100 | One complete good arithmetic-pattern input frame. | One good frame; 100 body octets; 0 zero pad octets. |
| C.T010 | T08-TX-010 | 1518 | One complete good arithmetic-pattern input frame. | One good frame; 1518 body octets; 0 zero pad octets. |
| C.T011 | T08-TX-011 | 42 | All forty-two submitted bytes are zero. | One good sixty-byte body with eighteen added zeros. |
| C.T012 | T08-TX-012 | 59 | Arithmetic pattern; overwrite terminal input byte with FF. | One good sixty-byte body ending FF then 00. |
| C.T013 | T08-TX-013 | 42 | Pause three logic cycles after every seventh accepted input byte. | One complete correct wire burst after FIFO commit. |
| C.T014 | T08-TX-014 | 59 | Pause seventeen logic cycles before presenting accepted last. | One correct padded burst, not an early partial burst. |
| C.T015 | T08-TX-015 | 60 | Fill queue until ready stalls; hold valid terminal payload unchanged. | Each accepted good frame eventually transmits once. |
| C.T016 | T08-TX-016 | 42 | Queue two identical complete frames while the first transmits. | Two independently initialized identical wire frames. |
| C.T017 | T08-TX-017 | 42 | Queue a 100-byte good frame followed by the 42-byte subject. | Both correct; subject identical to isolated 42-byte result. |
| C.T018 | T08-TX-018 | 100 | Queue a 42-byte good frame followed by the 100-byte subject. | Both correct; subject has no padding. |
| C.T019 | T08-TX-019 | 59 | Queue lengths 59,60,61,58 without unnecessary inter-input delay. | All four frames have independent correct lengths and FCS. |
| C.T020 | T08-TX-020 | 42 | Mark first short frame bad at accepted last; then submit a good subject. | Bad frame absent; one correct good subject on GMII. |
| C.T021 | T08-TX-021 | 42 | Assert coordinated reset during padding; settle; submit the subject again. | Old partial burst abandoned; new complete good frame. |
| C.T022 | T08-TX-022 | 61 | Send good RX traffic while queuing this TX input. | Independent correct TX wire burst and RX delivery. |

## Appendix D. Event-order traces

### D.1 Trace notation

Rows describe successive sampling events, not implementation state names.
L:n means the nth relevant rising logic clock edge.
R:n means the nth relevant rising receive clock edge.
T:n means the nth relevant rising transmit clock edge.
Cross-domain numbers do not imply coincident edges.
A star marks a beat that is accepted by valid and ready.
A dash means the field is unqualified or outside the local observation.
A trace may omit idle intervals that do not change the described obligation.
The legal environment drives input changes away from their sampling edge.
Reset rows intentionally cancel earlier traffic obligations.
These traces are examples of event ordering, not fixed DUT latency requirements.

### D.2 TX producer stall at a terminal byte

| Logic event | valid | ready | data | last | user | Accepted action |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| L:0 | 1 | 1 | penultimate | 0 | 0 | Append penultimate body byte |
| L:1 | 1 | 0 | terminal | 1 | 0 | No transfer |
| L:2 | 1 | 0 | terminal | 1 | 0 | No transfer |
| L:3 | 1 | 0 | terminal | 1 | 0 | No transfer |
| L:4 | 1 | 1 | terminal | 1 | 0 | Append and commit terminal byte |
| L:5 | 0 | - | - | - | - | No transfer |

There is only one terminal-byte transfer.
The producer must not withdraw valid in rows L:2 or L:3.
The FIFO must not commit at L:1 merely because last is visible.
The accepted body length is unchanged by the three-cycle stall.
The resulting wire burst contains neither duplicate terminal bytes nor a wire bubble.
Its eventual start time is not fixed by this table.

### D.3 RX terminal stall with two frames queued

Frame A is admitted C-tag TCI A007.
Frame B is admitted C-tag TCI 1016.
The list snapshot for B includes VID twenty-two.
Both complete frames have already committed to the RX FIFO.

| Logic event | valid | ready | last | tagged | TCI | Observation |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| L:0 | 1 | 1 | 0 | 0 | 0000 | A nonterminal byte transfers |
| L:1 | 1 | 0 | 1 | 1 | A007 | A terminal is presented, not accepted |
| L:2 | 1 | 0 | 1 | 1 | A007 | Entire A terminal payload stable |
| L:3 | 1 | 0 | 1 | 1 | A007 | B cannot overwrite A metadata |
| L:4 | 1 | 1 | 1 | 1 | A007 | A terminal transfers exactly once |
| later | 1 | 1 | 0 | 0 | 0000 | B begins after A |
| later | 1 | 1 | 1 | 1 | 1016 | B terminal carries B's original TCI |

TCI stability is checked while valid is high, not only on transfer.
A latest-RX-TCI side register cannot satisfy this trace.
A valid terminal output may be stalled for arbitrarily many legal logic cycles.
The test must keep queue capacity sufficient if it expects both frames.
No required number of empty output cycles between A and B is implied.

### D.4 Configuration snapshot and decoded latency

| RX event | Raw decoded valid | Raw offset | Configuration | Obligation |
| --- | ---: | --- | --- | --- |
| R:0 | 0 | - | Old | No frame snapshot yet |
| R:1 | 1 | 0 | Old | Snapshot all policy inputs together |
| R:2 | 1 | 1 | Old | Retain that snapshot |
| R:3 | 0 | - | New | Bubble does not end frame or resnapshot |
| R:4 | 1 | 2 | New | Continue using old snapshot |
| later | 1 | terminal | New | Current frame decides under old snapshot |
| later | 1 | 0 of next frame | New | Next frame takes new snapshot |

SFD may have occurred several RX cycles before R:1.
No implementation may substitute the SFD edge for R:1.
Do not drive a configuration update in a zero-delay race with a sampling edge.
A legal update is stable before the edge at which it is intended to be observed.
The table's decoded bubble is an internal-interface corner case.
It does not authorize a bubble inside an ordinary continuous GMII frame.

### D.5 Terminal-byte classification at offset seventeen

Use an 18-byte body with VID 7 allowed. At offsets 12–17 send `81 00 00 07 08 00`, asserting last only at offset 17. The outer type, TCI and inner type become complete at offsets 13, 15 and 17 respectively. Admit inner type 0800 with tagged=1 and TCI=0007. Changing byte 16 to 81 makes the same final byte complete nested 8100, which must be rejected. A pipeline may delay the whole terminal beat but must use that beat's actual byte, never a previous frame's or a stale register value.

### D.6 Rejection, CRC error and event precedence

| Frame | Enabled policy | Raw terminal bad | Committed output | VLAN-drop samples |
| --- | --- | ---: | --- | ---: |
| A | Admit | 0 | One complete frame if capacity permits | 0 |
| B | Deny | 0 | None | 1 |
| C | Admit | 1 | None | 0 |
| D | Deny | 1 | None | 0 |
| E | Bypass | 0 | One complete frame if capacity permits | 0 |
| F | Bypass | 1 | None | 0 |

Policy result alone does not determine integrity.
Frame D is not counted once for policy and once for FCS.
The VLAN event uses the raw terminal bad flag.
The synchronized logic-domain bad-FCS event can arrive later.
Do not wait for that delayed status to decide a receive-domain policy pulse.
No valid prefix from B, C, D or F may be visible at the output.

### D.7 FIFO rollback followed by an admitted frame

Write A's header and payload tentatively. Roll back A on policy rejection at its terminal. Begin a new tentative frame for the next legal B and commit it when MAC and policy both accept its terminal. Deliver only B when the consumer resumes. Even a ready consumer must see no valid prefix of A. Suppressing only A's terminal leaves an incomplete fragment, while suppressing earlier bytes can break boundary association. A bounded pipeline is permitted within the storage limit. Do not add a packet buffer.

### D.8 Coordinated reset with stalled metadata

Present A's terminal with A007 and ready=0. Assert coordinated reset to discard the queue, metadata and the monitor's expectation for A. Release resets in local order, keeping ready low until synchronizers settle. No old event may escape. Even if configuration is unchanged, B must take a new snapshot and commit. When ready returns, deliver only B's body and metadata.

### D.9 TX body and wire accounting ledger

| Quantity | L=42 | L=59 | L=60 | L=61 |
| --- | ---: | ---: | ---: | ---: |
| Accepted input bytes | 42 | 59 | 60 | 61 |
| Preamble bytes | 7 | 7 | 7 | 7 |
| SFD bytes | 1 | 1 | 1 | 1 |
| Copied body bytes | 42 | 59 | 60 | 61 |
| Added zero bytes | 18 | 1 | 0 | 0 |
| CRC-covered bytes | 60 | 60 | 60 | 61 |
| FCS bytes | 4 | 4 | 4 | 4 |
| Enabled GMII bytes | 72 | 72 | 72 | 73 |
| Minimum idle TX samples after burst | 12 | 12 | 12 | 12 |

Changing one ledger quantity to hide another mismatch is not a repair.
A sixty-byte wire body can still have an incorrect final input byte.
A correct body can still have a missing CRC update.
A correct isolated CRC can still have a broken next-frame initial state.
A repair must satisfy all ledgers in every queued frame.

### D.10 Queued frame epoch check

Submit A and B as separate complete good TX bodies.
Allow B to remain available while A is being transmitted.
Capture A and B as distinct enabled wire bursts.
Compute CRC(A body plus A pad) from FFFFFFFF.
Compute CRC(B body plus B pad) from FFFFFFFF independently.
Compare B with an isolated transmission of the identical B input.
B must be identical regardless of A's length and payload.
The test must not artificially insert a long FIFO-empty interval before B.
The IFG is still at least twelve idle TX samples.
There is no requirement for a new configuration handshake between A and B.
The correct repair must not depend on a host forcing the controller idle longer.

### D.11 Full-duplex independence

Drive receive traffic while transmitting queued frames.
Use unrelated TX and RX phases.
Use an RX policy that alternates admitted and denied frames.
Stall the logic RX consumer while TX continues.
Check TX CRC from TX bytes only.
Check RX CRC and policy from RX bytes and its snapshot only.
A receive drop must not perturb transmit CRC state.
A transmit bad-frame discard must not perturb receive metadata state.
Only coordinated reset intentionally cancels both traffic directions.
The fixed wrapper supplies distinct TX and RX clocks for this reason.


## Appendix E. Verification obligations

These checks define evidence to collect, not additional implementation features.
A candidate may choose its own testbench language and organization.
A failing check must carry enough context to reproduce the failing frame.
Use a reference frame record with bytes, snapshot, integrity and expected terminal metadata.
Keep expected records independent of the DUT's internal state or decision signals.

| ID | Scenario | Stimulus and checks |
| --- | --- | --- |
| T08-VERIFY-01 | TX length accounting | For lengths 42, 58, 59, 60 and 61, count preamble, SFD, input body, padding and FCS separately in each captured burst. |
| T08-VERIFY-02 | TX final input preservation | Compare every accepted byte before computing FCS, especially a nonzero final input byte followed by one pad byte. |
| T08-VERIFY-03 | TX padding CRC coverage | Check every short length with independent bit-serial CRC over the expected body and zero padding. Do not reuse the DUT LFSR. |
| T08-VERIFY-04 | TX fresh per-frame CRC | Queue long/short, short/long and repeated identical frames. Start each CRC at FFFFFFFF and compare to isolated transmission. |
| T08-VERIFY-05 | TX IFG | Queue minimum-length frames. Count at least twelve idle TX edges after the fourth FCS byte, excluding that byte. |
| T08-VERIFY-06 | TX input gaps | Pause the producer just before the last beat. Check that the committed burst stays continuous. |
| T08-VERIFY-07 | TX bad input discard | Mark the last beat of a short frame bad, then send a good long frame. Only the latter may reach the wire. |
| T08-VERIFY-08 | RX body oracle | Generate body and FCS independently. Compare all delivered bytes including tags and padding for distinct and repeated payloads. |
| T08-VERIFY-09 | RX FCS corruption | Flip one FCS bit in admitted, denied and bypass frames. Require bad-FCS reporting and no valid prefix. |
| T08-VERIFY-10 | RX GMII error | Inject body errors before and after tag decoding. Require whole-frame discard followed by recovery. |
| T08-VERIFY-11 | RX list packing | Assign four distinct VIDs and match each with only its own slot enabled, including slots 0 and 3. |
| T08-VERIFY-12 | RX validity mask | Exercise all 16 masks with fixed unique VIDs. Only the bit for the matching slot qualifies it. |
| T08-VERIFY-13 | RX priority independence | Use VID zero with nonzero PCP and DEI. An empty list cannot block an enabled flag, and a listed zero cannot override a cleared flag. |
| T08-VERIFY-14 | RX reserved precedence | Place VID 4095 in a valid slot. Reject both 0FFF and FFFF. |
| T08-VERIFY-15 | RX tag structure | Vary both type fields. Reject enabled S-tags and nested 8100/88A8 even when the VID matches. |
| T08-VERIFY-16 | RX short headers | Use lengths 13–18. Missing bytes cannot complete a field, even if zero extension would create a valid tag. |
| T08-VERIFY-17 | RX final header byte | End at offset 17 with inner type 0800 or 8100. Include the final byte in that frame's decision. |
| T08-VERIFY-18 | RX snapshot | Change enable, untagged, priority, mask and list after the first decoded byte. Retain the complete old snapshot for the current frame. |
| T08-VERIFY-19 | RX snapshot edge | Meet setup and hold at the decoded first-byte edge. Account for independent phases and MAC latency from the first wire byte. |
| T08-VERIFY-20 | RX bypass | Disable admission for C-tags, S-tags, nested, reserved and incomplete tags. Preserve bytes and CRC protection, with zero metadata and no policy event. |
| T08-VERIFY-21 | RX metadata association | Stall the earlier of two admitted frames with different TCIs. Compare each terminal beat against its own frame record. |
| T08-VERIFY-22 | RX metadata stability | Stall the terminal beat for at least eleven cycles. Check data, last, user, tagged and TCI on every stalled edge. |
| T08-VERIFY-23 | RX nonterminal metadata | Follow a long tagged frame with an untagged one. Require zero tagged and TCI on every valid nonterminal beat. |
| T08-VERIFY-24 | RX policy event timing | Count RX samples around the terminal byte. Denial produces one pulse for a good frame and none for a bad FCS. |
| T08-VERIFY-25 | RX rollback | Keep the consumer ready. Send a denied frame then an admitted one at minimum IFG. Require no denied prefix and an intact next frame. |
| T08-VERIFY-26 | RX overflow | Exhaust capacity with mixed tags and a stalled consumer. Drain earlier committed frames in order without assuming a fixed overflow threshold. |
| T08-VERIFY-27 | Clock variation | Vary logic frequency across 80, 100, 120 and 160 MHz and vary phases independently. Require identical bytes, decisions and metadata. |
| T08-VERIFY-28 | Reset with pending traffic | Reset during TX padding, a partial RX tag or a queued terminal stall. Clear the scoreboard and check that no old bytes or events reappear. |
| T08-VERIFY-29 | Synthesis closure | Elaborate all relative sources under the fixed top. Check new state, files, widened sideband and synthesis diagnostics separately from simulation. |
| T08-VERIFY-30 | Resource accounting | Count all added byte storage against the 32-byte allowance. Do not add a second frame buffer. |
| T08-VERIFY-31 | Delivery reproducibility | Run `run.sh` in a clean directory without `BENCH_SEED`, then with another seed. Require no cache, network or undocumented settings. |
| T08-VERIFY-32 | Measurement separation | Separate development, EDA and grading time. Count overlapping compilation, simulation and child processes only once. |

### E.33. Suggested frame record schema
A verification record may include a local frame number and reset epoch.
Include the exact body bytes before wire injection.
Include original length and any intentionally added TX padding.
Include a complete copy of the first-byte policy snapshot.
Include planned FCS corruption or GMII error location.
Include the expected policy result independent of MAC integrity.
Include expected delivery count and byte count.
Include expected terminal tagged and TCI when delivery is expected.
Include expected VLAN-drop sample count.
Include accepted-byte and observed-wire timestamps when useful.
The schema is guidance, not a required results.json format.
Do not put expected results into the synthesizable design.

### E.34. Useful failure reports
A TX mismatch should report frame number, input length and wire-body length.
Report the first differing body offset and both byte values.
For CRC mismatch report expected and captured four-octet FCS separately.
For queue dependence report the preceding frame's length and the subject frame's length.
An RX mismatch should report snapshot flags, valid mask and list slots.
Report outer type, original TCI, inner type and actual decoded body length.
For unexpected policy events report raw terminal bad and event sampling domain.
For metadata mismatch report the frame's expected TCI, not only the most recently received TCI.
For a stalled-bundle change report values before and after the offending edge.
For reset failures report epoch boundaries and local reset-release ordering.
Keep the effective seed and reproduction command.
Do not suppress a simulator's error exit code in the reproduction script.

### E.35. Results honesty
Functional self-tests and official independent acceptance are different evidence.
A self-reported pass does not award points.
A public smoke pass covers only a small subset.
A synthesis pass does not prove CRC or policy correctness.
A simulation pass does not prove synthesis or CDC correctness.
Generic cell counts do not establish routed timing or power.
An infrastructure failure must be identified separately from a candidate logic failure.
An unmet obligation must remain visible in the final README.
A partially delivered experiment must not be labelled complete.
Measurements from different specification revisions need separate labels.


## Appendix F. Glossary and unconstrained behavior

| ID | Term | Meaning and consequence |
| --- | --- | --- |
| F.1 | Accepted beat | A rising logic edge at which valid and ready are both one. Only accepted beats increment external stream byte counts. |
| F.2 | Presented beat | A byte with valid asserted, whether or not ready is high. A presented stalled RX byte must already have correct stable metadata. |
| F.3 | Body | Bytes from destination address through payload and any padding. Preamble, SFD and FCS are excluded. |
| F.4 | Submitted body | TX body bytes actually accepted from the system producer. The MAC can extend it with zero padding. |
| F.5 | Transmitted body | Body bytes actually emitted on GMII before FCS. It is the entire TX CRC coverage region. |
| F.6 | Terminal byte | The final qualified decoded or system body byte. It is not the fourth FCS octet. |
| F.7 | Frame atomicity | A rejected frame contributes no output bytes or valid prefix. Marking only a delivered terminal byte bad is insufficient. |
| F.8 | Tentative write | A frame-FIFO write before the terminal commit decision. It can be rolled back without exposing a frame. |
| F.9 | Commit | Making a complete good frame available to the FIFO reader. It does not mean the consumer has already accepted every byte. |
| F.10 | Rollback | Discarding an uncommitted frame from its tentative start. It must not damage earlier committed frames. |
| F.11 | Delivered frame | A committed frame whose terminal output beat has been accepted. Its byte sequence is measured using handshakes. |
| F.12 | Bypass | Admission disabled by the frame's frozen snapshot. MAC integrity and FIFO protections remain active. |
| F.13 | Policy denial | Enabled admission rejects the header or VID. A MAC-bad denied frame has no VLAN policy pulse. |
| F.14 | MAC bad | The existing receive decoder marks the raw terminal bad. It takes precedence over policy-drop reporting. |
| F.15 | Overflow | Queue capacity or legacy oversize protection discards traffic. It is not by itself a VLAN policy rejection. |
| F.16 | C-tag | Outer network-order field 8100 with TCI and inner type. This task supports exactly one enabled C-tag. |
| F.17 | S-tag | Outer network-order field 88A8. Enabled policy rejects it; bypass does not add a rejection. |
| F.18 | Nested tag | C-tag inner type 8100 or 88A8. It is structurally rejected before VID admission. |
| F.19 | TCI | The sixteen-bit tag control information field. PCP, DEI and VID bits are preserved as one numeric word. |
| F.20 | PCP | TCI bits 15:13, a value from zero to seven. No scheduler or QoS policy is added. |
| F.21 | DEI | TCI bit twelve. No congestion policy is added. |
| F.22 | VID | TCI bits 11:0. Zero is priority, 4095 is reserved, others use the list. |
| F.23 | Qualified slot | A VID-list entry whose corresponding validity bit is one. Invalid slot contents cannot match. |
| F.24 | Snapshot | All policy fields copied at first decoded valid body byte. It governs the entire decoded frame. |
| F.25 | Network order | The high octet of a multi-octet header field appears first. 8100 is transmitted as 81 then 00. |
| F.26 | FCS octet order | The least-significant complemented CRC octet appears first. This differs from numeric header field order. |
| F.27 | IFG | Idle GMII clock samples between enabled frame bursts. It is not CRC-covered body data. |
| F.28 | Bubble | A cycle without a qualified internal or stream byte. It does not by itself terminate the current frame. |
| F.29 | Traffic epoch | The interval after one settled coordinated reset and before the next. Old frame state cannot cross into the next epoch. |
| F.30 | CDC | Transfer of data or events between independently clocked domains. A synchronized word must remain coherently associated with its frame. |
| F.31 | EDA wall time | Union of wall-clock intervals occupied by relevant tools. Parallel child CPU times are not added as elapsed time. |
| F.32 | Experimental PPA | A pending measurement without a frozen physical reference. It is not automatically zero or full score. |

### F.33. Values intentionally not specified
Invalid-cycle AXI data values are unqualified.
Invalid-cycle AXI last values are unqualified.
Invalid-cycle RX metadata values are unqualified.
Idle GMII TX data values are unqualified.
Exact system-to-wire startup latency is not fixed.
Exact receive-to-delivery startup latency is not fixed.
Exact synchronized legacy-status latency is not fixed.
An exact maximum queued-packet count is not promised.
Behavior for independent single-domain reset is outside scope.
Behavior for unmodelled PHY faults is outside scope.
Behavior for jumbo traffic is not promoted to a new supported feature.
Correctness is still required for every explicitly supported input.

### F.34. Requirements that must not be invented
Do not add destination filtering because the source contains addresses.
Do not add a host register bus because the feature has configuration.
Do not add PAUSE processing because its EtherType is familiar.
Do not add VLAN stripping because metadata already identifies the tag.
Do not add PCP-based denial or scheduling.
Do not add DEI-based denial.
Do not accept reserved VID merely because it appears in the list.
Do not treat a list VID-zero match as a priority-flag override.
Do not reject a bypass tag using enabled-policy structural rules.
Do not define bubbles as frame boundaries.
Do not define timer or token limits inside the RTL.
Do not widen the task into full IEEE compliance without a new specification revision.

### F.35. Submission close-out checklist
All required top names and widths remain unchanged.
Every active RTL file is listed by a relative path.
The frame repair works for isolated, overlapping, wraparound and reset-separated frames.
VLAN admission follows the complete ordered decision.
No denied or corrupt RX prefix escapes.
Terminal metadata is frame-associated and stable under stalls.
Policy pulse counting uses the receive domain and MAC-error precedence.
Added data storage respects the allowance.
Self-tests and synthesis were actually executed.
run.sh reproduces results without external cache or custom mandatory settings.
README documents limitations and measured evidence honestly.
No PPA points are claimed before reference freeze.
The submitted revision and starter input identity are recorded.

## Appendix G. Frame-transaction stress obligations

### G.1 Retained frames are not the current transaction

Provide a good frame A followed by another complete good frame B.
Delay delivery of A so that B can complete before A has fully drained.
Follow B with frame C whose terminal indication requires atomic discard.
On TX, C may carry a terminal input bad flag.
On RX, C may have incorrect FCS or be denied by enabled VLAN policy.
A and B remain deliverable in order; C contributes no output bytes.
An implementation cannot silently merge B and a following good frame D.
Frame D must survive discard recovery with its own payload and terminal metadata.
CRC validity alone is insufficient evidence: every body byte and boundary matters.

### G.2 Backpressure release during an incomplete frame

Hold the RX sink while A and B complete and are retained.
Begin receiving C and release the sink before C's final integrity result exists.
The sink may consume A and B while C continues arriving.
It MUST NOT consume even one body byte from C unless C later commits as good.
In the corrupt-C variant, total delivered bytes equal exactly A plus B.
Do not declare success merely because C never produces a terminal output beat.
The terminal metadata of A and B must remain associated with those frames.
Synchronization latency may delay A or B; it cannot justify publishing C's prefix.

### G.3 Exhaustion and discard recovery

Hold the RX sink long enough to exhaust the configured FIFO capacity.
Use supported-length frames; oversized or malformed wire traffic is not required.
An overflow may discard the arriving frame that cannot be retained in full.
Frames already retained before that overflow MUST remain byte-exact and ordered.
After release and drain, a subsequent supported good frame must be deliverable.
Ordinary capacity overflow alone does not generate a VLAN-policy-drop event.
Do not infer a fixed maximum packet count from the FIFO depth.
Prefetch and output registers can change occupied capacity by a small amount.
Verification must choose enough incoming data to force exhaustion regardless.

### G.4 Reuse, clocks and reset

Repeat admitted and discarded transactions without resetting between repetitions.
Transfer more than two FIFO capacities of retained body data over the sequence.
Drain between batches as needed; wrapping addresses is not itself an overflow.
Vary payloads, lengths, stall duration and supported system-clock phase/rate.
The same invariants apply on both sides of the circular address wrap.
Do not discard the FIFO's full/empty epoch information to simplify address arithmetic.
Accepted-beat count, complete-frame count and publication timing are different facts.
Coordinated reset clears queued and incomplete transactions as specified in section 4.
Independent single-domain reset remains outside this task's supported contract.

### G.5 Repair evidence

Supply self-checking tests for the overlapping cases, not only isolated good packets.
Document the failing external symptom and the repaired transaction invariant.
Explain why a change does not revoke earlier retained frames or expose later prefixes.
Re-run padding/FCS, VLAN decisions, snapshot and metadata regressions after the repair.
Do not count implementation-internal assertions as an independent wire/body scoreboard.
Test cases may use any legal values; the catalogue does not authorize special cases.
No corrected source, internal signal trace or hidden judge is supplied as the answer.
