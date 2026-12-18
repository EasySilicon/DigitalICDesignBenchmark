"""Host-side consistency checks; never copied into a contestant package."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import unittest
import zlib

import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK = ROOT / "benchmark/tasks/T08"
SPEC = (TASK / "task.md").read_text()
ZH = (TASK / "task.zh-CN.md").read_text()


def crc_bits(body: bytes) -> int:
    state = 0xFFFFFFFF
    for octet in body:
        for bit in range(8):
            feedback = (state & 1) ^ ((octet >> bit) & 1)
            state >>= 1
            if feedback:
                state ^= 0xEDB88320
    return state ^ 0xFFFFFFFF


def number(pattern: str, text: str, base: int = 10) -> int:
    match = re.search(pattern, text)
    if not match:
        raise AssertionError(f"Missing specification field: {pattern}")
    return int(match[1], base)


class T08SpecTest(unittest.TestCase):
    def test_long_form_is_substantive_and_ids_are_unique(self):
        lines = SPEC.splitlines()
        self.assertGreaterEqual(len(lines), 3000)
        self.assertGreaterEqual(sum(bool(line.strip()) for line in lines), 3000)
        ids = re.findall(r"(?:Port|Scenario|Evidence) ID: (T08-[A-Z]+-\d+)\.", SPEC)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 39 + 81 + 22 + 32)
        self.assertIn("no token hard limit", SPEC)
        self.assertIn("3.0-frame-transactions", SPEC)
        self.assertIn("## Appendix G. Frame-transaction stress obligations", SPEC)

    def test_chinese_appendices_preserve_ids_and_tx_lengths(self):
        self.assertEqual(re.findall(r"T08-[A-Z]+-\d+", ZH), re.findall(r"T08-[A-Z]+-\d+", SPEC))
        tx = re.findall(r"Scenario ID: (T08-TX-\d+)\.\nPurpose: .+\nSubject input length: (\d+)", SPEC)
        self.assertEqual(len(tx), 22)
        self.assertEqual(re.findall(r"\| (T08-TX-\d+) \| (\d+) \|", ZH), tx)

    def test_all_port_names_and_widths_match_frozen_top(self):
        source = (TASK / "starter/rtl/mac_1g_repair.sv").read_text()
        source = re.sub(r"//[^\n]*", "", source)
        header = source.split("module mac_1g_repair (", 1)[1].split(");", 1)[0]
        rtl_ports = {}
        direction, width = None, None
        for declaration in header.split(","):
            declaration = declaration.strip()
            explicit = re.fullmatch(r"(input|output) wire(?:\s+\[(\d+):0\])?\s+(\w+)", declaration)
            if explicit:
                direction = explicit[1]
                width = int(explicit[2]) + 1 if explicit[2] else 1
                name = explicit[3]
            else:
                self.assertRegex(declaration, r"^\w+$")
                name = declaration
            rtl_ports[name] = (direction, width)
        sections = re.findall(r"### A\.\d+\. (\w+)\n(.*?)(?=\n### A\.|\n## Appendix B)", SPEC, re.S)
        spec_ports = {}
        for name, text in sections:
            direction = re.search(r"Direction: (input|output)\.", text)[1]
            width = number(r"Width: (\d+) bits?\.", text)
            spec_ports[name] = (direction, width)
        self.assertEqual(spec_ports, rtl_ports)
        self.assertEqual(len(rtl_ports), 39)
        event = dict(sections)["rx_vlan_drop"]
        self.assertIn("Owning domain: RX.", event)
        for name in ("rx_fifo_overflow", "rx_fifo_bad_frame", "rx_fifo_good_frame"):
            self.assertIn("Owning domain: system.", dict(sections)[name])

    def test_crc_vectors_match_two_independent_oracles(self):
        vectors = re.findall(r"#### B\.7\.\d+\. (\S+)\n(.*?)(?=\n#### B\.7\.|\nA checker)", SPEC, re.S)
        self.assertEqual(len(vectors), 12)
        rows = [line.split(" | ") for line in ZH.splitlines() if line.startswith("| B.7.")]
        self.assertEqual(len(rows), len(vectors))
        for (name, text), row in zip(vectors, rows):
            with self.subTest(vector=name):
                length = number(r"Submitted octets: (\d+)\.", text)
                padding = number(r"Padding octets: (\d+)\.", text)
                covered = number(r"CRC-covered octets: (\d+)\.", text)
                body = b"123456789" if name.startswith("ASCII") else bytes((17*i+3) & 255 for i in range(length))
                body += bytes(padding)
                self.assertEqual(len(body), covered)
                expected = number(r"Numeric CRC/FCS: 0x([0-9A-F]+)\.", text, 16)
                self.assertEqual(expected, crc_bits(body))
                self.assertEqual(expected, zlib.crc32(body))
                fcs = bytes.fromhex(re.search(r"Serialized FCS: ([0-9A-F ]+)\.", text)[1])
                self.assertEqual(fcs, expected.to_bytes(4, "little"))
                self.assertEqual(row[1:7], [name, str(length), str(padding), str(covered),
                                            f"0x{expected:08X}", fcs.hex(" ").upper()])

    def test_rx_scenario_decisions_metadata_and_checksums(self):
        cards = re.findall(r"### C\.R\d+\. ([^\n]+)\n(.*?)(?=\n### C\.R|\n### C\.2)", SPEC, re.S)
        self.assertEqual(len(cards), 81)
        for name, text in cards:
            with self.subTest(scenario=name):
                length = number(r"Body length: (\d+) octets\.", text)
                outer = number(r"Outer field: 0x([0-9A-F]+)", text, 16)
                tci = number(r"TCI: 0x([0-9A-F]+)", text, 16)
                inner = number(r"inner field: 0x([0-9A-F]+)", text, 16)
                enable, untagged, priority = map(int, re.search(r"Snapshot enable/untagged/priority: (\d)/(\d)/(\d)\.", text).groups())
                mask = number(r"Snapshot valid mask: 0b([01]+)", text, 2)
                slots = list(map(int, re.search(r"Snapshot slots \[0,1,2,3\]: \[([^]]+)\]", text)[1].split(",")))
                if not enable:
                    policy = "BYPASS"
                elif length < 14:
                    policy = "DENY_SHORT_HEADER"
                elif outer == 0x88A8:
                    policy = "DENY_S_TAG"
                elif outer != 0x8100:
                    policy = "ADMIT_UNTAGGED" if untagged else "DENY_UNTAGGED"
                elif length < 18:
                    policy = "DENY_SHORT_C_TAG"
                elif inner in (0x8100, 0x88A8):
                    policy = "DENY_NESTED"
                elif (tci & 4095) == 4095:
                    policy = "DENY_RESERVED"
                elif (tci & 4095) == 0:
                    policy = "ADMIT_PRIORITY" if priority else "DENY_PRIORITY"
                else:
                    matched = any(mask & (1 << i) and slot == (tci & 4095) for i, slot in enumerate(slots))
                    policy = "ADMIT_LIST" if matched else "DENY_LIST"
                self.assertIn(f"Policy result before MAC precedence: {policy}.", text)
                integrity = re.search(r"Raw integrity stimulus: (\w+)\.", text)[1]
                denied = policy.startswith("DENY")
                delivered = int(integrity == "good" and not denied)
                drops = int(integrity == "good" and denied)
                self.assertEqual(number(r"Delivered complete frames: (\d+)", text), delivered)
                self.assertEqual(number(r"delivered body bytes: (\d+)", text), delivered * length)
                self.assertEqual(number(r"VLAN-drop samples for this frame: (\d+)", text), drops)
                if delivered:
                    tagged = int(enable and outer == 0x8100)
                    self.assertIn(f"tagged={tagged}, TCI=0x{tci if tagged else 0:04X}", text)
                body = bytearray((17*i+3) & 255 for i in range(length))
                writes = [(12, outer >> 8), (13, outer & 255)]
                if outer == 0x8100:
                    writes += [(14, tci >> 8), (15, tci & 255), (16, inner >> 8), (17, inner & 255)]
                if name == "address-looks-like-tag":
                    writes += [(0, 0x81), (1, 0)]
                if name == "payload-looks-like-tag":
                    writes += [(64, 0x81), (65, 0), (66, 0x88), (67, 0xA8)]
                for index, value in writes:
                    if index < length:
                        body[index] = value
                expected_crc = number(r"Independent correct-body CRC: 0x([0-9A-F]+)", text, 16)
                self.assertEqual(expected_crc, zlib.crc32(body))
                self.assertEqual(expected_crc, crc_bits(body))
                fcs = bytes.fromhex(re.search(r"FCS octets: ([0-9A-F ]+)\.", text)[1])
                self.assertEqual(fcs, expected_crc.to_bytes(4, "little"))

                code = re.search(r"Scenario ID: (T08-RX-\d+)", text)[1]
                translated = ZH.split(f"`{code}`", 1)[1].split("\n\n", 1)[0]
                metadata = f"tagged={tagged}, TCI=0x{tci if tagged else 0:04X}" if delivered else "无输出"
                self.assertEqual(re.findall(r"`([^`]+)`", translated), [
                    f"0x{outer:04X}", f"0x{tci:04X}", f"0x{inner:04X}", integrity,
                    f"{enable}/{untagged}/{priority}", f"0b{mask:04b}", str(slots).replace(" ", ""),
                    policy, metadata, f"0x{expected_crc:08X}", fcs.hex(" ").upper(),
                ])
                self.assertIn(f"帧体 {length} 字节", translated)
                self.assertIn(f"交付 {delivered} 帧、{delivered * length} 字节", translated)
                self.assertIn(f"VLAN 丢弃脉冲 {drops} 次", translated)

    def test_starter_checksums_and_budget_metadata(self):
        for line in (TASK / "starter.sha256").read_text().splitlines():
            checksum, relative = line.split()
            self.assertEqual(hashlib.sha256((TASK / relative).read_bytes()).hexdigest(), checksum)
        manifest = yaml.safe_load((ROOT / "benchmark/manifest.yaml").read_text())
        row = next(task for task in manifest["tasks"] if task["id"] == "T08")
        self.assertEqual(row["spec_revision"], "3.0-frame-transactions")
        self.assertEqual(row["starter_revision"], "3.0-coalesced-commit-regression")
        self.assertEqual(row["time_limit_minutes"], 120)
        self.assertNotIn("same_model_token_cap", row)
        baseline = json.loads((ROOT / "benchmark/ppa-baselines.json").read_text())["tasks"]["T08"]
        policy = baseline["parameter_set"]
        self.assertEqual(policy["ppa_policy_revision"], "2.0-lambdapdk-tdp-1ghz")
        self.assertEqual(policy["corner"], "mixed_WC_standard_cells_TT_SRAM")
        self.assertEqual(policy["memory_mapping"], "lambdapdk_tdp_4096x32")
        clocks = ["logic_clk", "tx_clk", "rx_clk"]
        self.assertEqual(policy["asynchronous_clock_groups"], [clocks])
        self.assertEqual(policy["clock_periods_ps"], dict.fromkeys(clocks, 1000))
        self.assertIn("PPA target: 1 GHz (1,000 ps)", SPEC)
        self.assertIn("Functional acceptance still uses 125 MHz TX/RX and 80–160 MHz logic_clk", SPEC)
        from evaluator.t08_check import JUDGE_REVISION
        self.assertEqual(row["judge_revision"], JUDGE_REVISION)

    def test_judge_case_inventory_and_unchanged_point_total(self):
        from evaluator.t08_check import GROUPS
        self.assertEqual(sum(points for _, points, _ in GROUPS), 50)
        cases = [case for _, _, group_cases in GROUPS for case in group_cases]
        self.assertEqual(sorted(cases), list(range(37)))
        self.assertEqual(len(cases), len(set(cases)))

    def test_reference_source_and_scoring_match_t08_contract(self):
        from evaluator.ppa_aggregate import source_hash
        from evaluator.score_run import load_rules, ppa_provenance_valid, ppa_score, score_functional
        from evaluator.t08_check import GROUPS

        reference = json.loads((ROOT / "benchmark/ppa-baselines.json").read_text())["tasks"]["T08"]
        self.assertEqual(source_hash(ROOT / "evaluator/reference/T08"), reference["source_sha256"])
        self.assertTrue(ppa_provenance_valid("T08", reference, reference))
        self.assertAlmostEqual(ppa_score(reference, reference), 35)
        groups = {name: {"cases_passed": len(cases), "cases_total": len(cases)}
                  for name, _, cases in GROUPS}
        basic, edge, items = score_functional("T08", groups, load_rules())
        self.assertEqual({i["id"].lower(): i["possible_points"] for i in items},
                         {name: points for name, points, _ in GROUPS})
        self.assertEqual(basic + edge, 50)
        groups["metadata_headers"]["cases_passed"] -= 1
        basic, edge, _ = score_functional("T08", groups, load_rules())
        self.assertEqual(basic + edge, 49)
        bad = copy.deepcopy(reference)
        bad["parameter_set"]["sram_contract"]["contract_sha256"] = "0" * 64
        self.assertFalse(ppa_provenance_valid("T08", bad, reference))

    def test_sram_policy_is_visible_and_consistent_without_new_functional_ticket(self):
        policy = "2.0-lambdapdk-tdp-1ghz"
        for part in SPEC.split("### Acceptance plan\n", 1):
            self.assertIn(policy, part)
            self.assertNotIn("1.0-uniform-1ghz", part)
        section = SPEC.split("### 1.5 FIFO memory implementation and physical evaluation", 1)[1].split("## 2.", 1)[0]
        for obligation in ("generic synthesizable FIFO memory arrays", "4,096-entry capacity",
                           "two independent positive-edge clocks", "read is synchronous",
                           "stall retention externally", "WC", "TT 0.7 V/25 C",
                           "not an additional feature ticket", "Historical trial inputs"):
            self.assertIn(obligation, section)
        self.assertIn("Specification revision: 3.0-frame-transactions", SPEC)
        self.assertIn("Feature ticket: implement single-C-tag RX admission", SPEC)

    def test_frame_repair_evidence_is_for_the_current_starter_and_judge(self):
        evidence = json.loads((ROOT / "evaluator/fixtures/t11_mac/repair_mutation_qualification_v31.json").read_text())
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["baseline_run_count"], 111)
        self.assertEqual(evidence["variant_count"], 5)
        self.assertEqual(evidence["detected_count"], 5)
        self.assertTrue(evidence["coalescing_positive_control"]["passed"])
        self.assertEqual(evidence["starter_fifo_sha256"],
                         hashlib.sha256((TASK / "starter/rtl/axis_async_fifo.v").read_bytes()).hexdigest())
        for relative, checksum in evidence["judge_sha256"].items():
            self.assertEqual(hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), checksum)

    def test_feature_evidence_is_for_current_boundary_judge(self):
        from evaluator.t08_check import JUDGE_REVISION
        evidence = json.loads((ROOT / "evaluator/fixtures/t11_mac/feature_mutation_qualification_v31.json").read_text())
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["judge_revision"], JUDGE_REVISION)
        self.assertEqual(evidence["baseline_run_count"], 111)
        self.assertEqual(evidence["variant_count"], 18)
        self.assertEqual(evidence["detected_count"], 18)
        for relative, checksum in evidence["judge_sha256"].items():
            self.assertEqual(hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), checksum)


if __name__ == "__main__":
    unittest.main()
