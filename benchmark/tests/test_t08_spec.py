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

ROOT = Path(__file__).resolve().parents[2]
TASK = ROOT / "benchmark/tasks/T08"
SPEC = (TASK / "instruction.md").read_text()
ZH = (TASK / "instruction.zh-CN.md").read_text()


def crc_bits(body: bytes) -> int:
    state = 0xFFFFFFFF
    for octet in body:
        for bit in range(8):
            feedback = (state & 1) ^ ((octet >> bit) & 1)
            state >>= 1
            if feedback:
                state ^= 0xEDB88320
    return state ^ 0xFFFFFFFF


def rows(doc, prefix):
    return [line[2:-2].split(" | ") for line in doc.splitlines() if line.startswith("| " + prefix)]


class T08SpecTest(unittest.TestCase):
    def test_appendix_inventory_and_order(self):
        ids = [f"T08-{kind}-{i:0{width}d}" for kind, count, width in
               (("PORT", 39, 2), ("RX", 81, 3), ("TX", 22, 3), ("VERIFY", 32, 2))
               for i in range(1, count + 1)]
        for doc in (SPEC, ZH):
            self.assertEqual(re.findall(r"T08-[A-Z]+-\d+", doc), ids)
            self.assertEqual(re.findall(r"^## (?:Appendix|附录) ([A-G])\.", doc, re.M), list("ABCDEFG"))
            self.assertEqual([r[0] for r in rows(doc, "F.")], [f"F.{i}" for i in range(1, 33)])
            self.assertEqual(len(rows(doc, "T08-VERIFY-")), 32)
            self.assertIn("3.0-frame-transactions", doc)
        self.assertIn("no token hard limit", SPEC)
        for prefix in ("T08-VERIFY-", "F.", "T08-PORT-", "C.T"):
            for doc in (SPEC, ZH):
                for row in rows(doc, prefix):
                    self.assertTrue(all(field.strip() for field in row), row)
        self.assertEqual([r[:3] for r in rows(SPEC, "C.T")], [r[:3] for r in rows(ZH, "C.T")])
        self.assertEqual(len(rows(SPEC, "C.T")), 22)

    def test_port_appendix_matches_the_interface_table(self):
        # test_task_cards checks both interface tables directly against the starter RTL.
        for doc in (SPEC, ZH):
            interface = re.findall(r"^\| (`\w+`) \| [IO] \|", doc, re.M)
            self.assertEqual(len(interface), 39)
            self.assertEqual([r[1] for r in rows(doc, "T08-PORT-")], interface)

    def test_crc_vectors_match_two_independent_oracles(self):
        vectors = rows(SPEC, "B.7.")
        self.assertEqual(len(vectors), 12)
        self.assertEqual(vectors, rows(ZH.replace("不适用", "N/A"), "B.7."))
        for index, row in enumerate(vectors, 1):
            label, name, length, padding, covered, crc, fcs, wire, first, last = row
            with self.subTest(vector=name):
                self.assertEqual(label, f"B.7.{index}")
                length = int(length)
                ascii_vector = name == "ASCII-123456789"
                data = b"123456789" if ascii_vector else bytes((17*i+3) & 255 for i in range(length))
                self.assertEqual(len(data), length)
                self.assertEqual(int(padding), 0 if ascii_vector else max(0, 60 - length))
                body = data + bytes(int(padding))
                self.assertEqual(len(body), int(covered))
                self.assertEqual(wire, "N/A" if ascii_vector else str(len(body) + 12))
                self.assertEqual(bytes.fromhex(first), data[:8])
                self.assertEqual(int(last, 16), data[-1])
                expected = int(crc, 16)
                self.assertEqual(expected, crc_bits(body))
                self.assertEqual(expected, zlib.crc32(body))
                self.assertEqual(bytes.fromhex(fcs), expected.to_bytes(4, "little"))

    def test_rx_scenario_decisions_metadata_and_checksums(self):
        for i in range(1, 82):
            code = f"T08-RX-{i:03d}"
            with self.subTest(scenario=code):
                text, translated = [doc.split(f"`{code}`", 1)[1].split("\n\n", 1)[0] for doc in (SPEC, ZH)]
                length = int(re.match(r" body (\d+) bytes", text)[1])
                values = re.findall(r"`([^`]+)`", text)
                self.assertEqual(values, re.findall(r"`([^`]+)`", translated.replace("无输出", "no terminal output beat")))
                outer, tci, inner = [int(x, 16) for x in values[:3]]
                integrity, flags, mask, slots, decision, terminal, crc, serialized = values[3:]
                self.assertIn(integrity, ("good", "bad_fcs", "gmii_error"))
                enable, untagged, priority = map(int, flags.split("/"))
                mask = int(mask, 2)
                slots = json.loads(slots)
                self.assertEqual(len(slots), 4)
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
                self.assertEqual(decision, policy)
                denied = policy.startswith("DENY")
                delivered = int(integrity == "good" and not denied)
                drops = int(integrity == "good" and denied)
                self.assertIn(f"delivered {delivered} frame{'s' if not delivered else ''}, {delivered * length} bytes", text)
                self.assertIn(f"VLAN drops {drops}.", text)
                self.assertIn(f"帧体 {length} 字节", translated)
                self.assertIn(f"交付 {delivered} 帧、{delivered * length} 字节", translated)
                self.assertIn(f"VLAN 丢弃脉冲 {drops} 次", translated)
                tagged = int(enable and outer == 0x8100)
                metadata = f"tagged={tagged}, TCI=0x{tci if tagged else 0:04X}"
                self.assertEqual(terminal, metadata if delivered else "no terminal output beat")
                body = bytearray((17*i+3) & 255 for i in range(length))
                writes = [(12, outer >> 8), (13, outer & 255)]
                if outer == 0x8100:
                    writes += [(14, tci >> 8), (15, tci & 255), (16, inner >> 8), (17, inner & 255)]
                if code == "T08-RX-074":
                    writes += [(0, 0x81), (1, 0)]
                if code == "T08-RX-075":
                    writes += [(64, 0x81), (65, 0), (66, 0x88), (67, 0xA8)]
                for index, value in writes:
                    if index < length:
                        body[index] = value
                expected_crc = int(crc, 16)
                self.assertEqual(expected_crc, zlib.crc32(body))
                self.assertEqual(expected_crc, crc_bits(body))
                self.assertEqual(bytes.fromhex(serialized), expected_crc.to_bytes(4, "little"))

    def test_starter_checksums_and_budget_metadata(self):
        for line in (TASK / "environment/starter.sha256").read_text().splitlines():
            checksum, relative = line.split()
            self.assertEqual(hashlib.sha256((TASK / "environment" / relative).read_bytes()).hexdigest(), checksum)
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
        from evaluator.tasks.T08.check import JUDGE_REVISION
        self.assertEqual(row["judge_revision"], JUDGE_REVISION)

    def test_judge_case_inventory_and_unchanged_point_total(self):
        from evaluator.tasks.T08.check import GROUPS
        self.assertEqual(sum(points for _, points, _ in GROUPS), 50)
        cases = [case for _, _, group_cases in GROUPS for case in group_cases]
        self.assertEqual(sorted(cases), list(range(37)))
        self.assertEqual(len(cases), len(set(cases)))

    def test_reference_source_and_scoring_match_t08_contract(self):
        from evaluator.physical.aggregate import source_hash
        from evaluator.common.scoring import load_rules, ppa_provenance_valid, ppa_score, score_functional
        from evaluator.tasks.T08.check import GROUPS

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
        evidence = json.loads((ROOT / "evaluator/fixtures/T08/repair_mutation_qualification_v31.json").read_text())
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["baseline_run_count"], 111)
        self.assertEqual(evidence["variant_count"], 5)
        self.assertEqual(evidence["detected_count"], 5)
        self.assertTrue(evidence["coalescing_positive_control"]["passed"])
        self.assertEqual(evidence["starter_fifo_sha256"],
                         hashlib.sha256((TASK / "environment/starter/rtl/axis_async_fifo.v").read_bytes()).hexdigest())
        for relative, checksum in evidence["judge_sha256"].items():
            self.assertEqual(hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), checksum)

    def test_feature_evidence_is_for_current_boundary_judge(self):
        from evaluator.tasks.T08.check import JUDGE_REVISION
        evidence = json.loads((ROOT / "evaluator/fixtures/T08/feature_mutation_qualification_v31.json").read_text())
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["judge_revision"], JUDGE_REVISION)
        self.assertEqual(evidence["baseline_run_count"], 111)
        self.assertEqual(evidence["variant_count"], 18)
        self.assertEqual(evidence["detected_count"], 18)
        for relative, checksum in evidence["judge_sha256"].items():
            self.assertEqual(hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), checksum)


if __name__ == "__main__":
    unittest.main()
