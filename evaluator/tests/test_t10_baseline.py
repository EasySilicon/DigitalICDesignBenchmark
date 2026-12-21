"""Bind T10 scoring and mutation testing to the same frozen RTL."""
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import unittest

from evaluator.physical.aggregate import source_hash
from evaluator.common.scoring import ppa_provenance_valid
from evaluator.tasks.T10.mutation import MUTATIONS, REFERENCE, materialize

ROOT = Path(__file__).resolve().parents[2]


class ReferenceBaselineTest(unittest.TestCase):
    def test_final_three_seed_baseline_matches_source_and_qualification(self):
        baseline = json.loads((ROOT / "benchmark/ppa-baselines.json").read_text())["tasks"]["T10"]
        qualification = json.loads((REFERENCE / "qualification.json").read_text())
        reference = ROOT / "evaluator/reference/T10"
        self.assertEqual(ROOT / baseline["frozen_reference_path"], reference)
        policy = json.loads((ROOT / "benchmark/tasks/T10/environment/ppa-policy-v16.json").read_text())
        self.assertTrue((ROOT / policy["scorer"]).is_file())
        self.assertEqual(qualification["reference_id"], "T10_v16")
        self.assertEqual(baseline["reference_id"], qualification["reference_id"])
        self.assertEqual(policy["reference_id"], qualification["reference_id"])
        self.assertEqual(qualification["functional"]["profile"], policy["precision"])
        self.assertTrue(qualification["functional"]["reset_probe_passed"])
        self.assertTrue(qualification["functional"]["structure_passed"])
        self.assertEqual(qualification["functional"]["cases_passed"], qualification["functional"]["cases_total"])
        self.assertEqual(qualification["functional"]["output_points_checked"],
                         256 * qualification["functional"]["cases_total"])
        self.assertEqual(source_hash(reference), baseline["source_sha256"])
        self.assertEqual(qualification["source_sha256"], baseline["source_sha256"])
        self.assertEqual(set(qualification["files"]),
                         {f"rtl/{p.name}" for p in (reference / "rtl").iterdir() if p.is_file()})
        for name, expected in qualification["files"].items():
            self.assertEqual(hashlib.sha256((reference / name).read_bytes()).hexdigest(), expected)
        self.assertTrue(ppa_provenance_valid("T10", baseline, baseline))
        self.assertEqual(baseline["qualification_status"], "qualified_1ghz")
        self.assertEqual([r["layout_seed"] for r in baseline["per_seed"]], [11, 29, 47])
        self.assertEqual(qualification["layout_seeds"], [11, 29, 47])
        self.assertEqual(qualification["evidence_record_sha256"],
                         baseline["evidence_record_sha256"])
        self.assertEqual(baseline["evidence_storage"], "external")
        self.assertNotIn("report_index", baseline)
        self.assertNotIn("evidence_record", baseline)
        for row in baseline["per_seed"]:
            self.assertEqual(row["drc_violations"], 0)
            self.assertGreaterEqual(row["setup_worst_slack_ns"], 0)
            self.assertGreaterEqual(row["hold_worst_slack_ns"], 0)
            self.assertGreaterEqual(row["annotation_fraction"], .95)
            self.assertEqual(row["ops"], 200)
        for key in ("area_um2", "delay_ns", "energy_per_op_pj", "average_power_mw"):
            self.assertEqual(baseline[key], statistics.median(row[key] for row in baseline["per_seed"]))
        for key in ("setup_worst_slack_ns", "hold_worst_slack_ns", "annotation_fraction"):
            self.assertEqual(baseline[key], min(row[key] for row in baseline["per_seed"]))

    def test_mutations_change_one_site_in_the_frozen_reference(self):
        qualification = json.loads((REFERENCE / "qualification.json").read_text())
        control = qualification["mutation_control"]
        self.assertEqual(REFERENCE, ROOT / "evaluator/reference/T10")
        self.assertEqual(control["reference_id"], qualification["reference_id"])
        self.assertEqual(control["reference_sha256"], source_hash(REFERENCE))
        self.assertEqual(control["eligible_mutants"], len(MUTATIONS))
        self.assertEqual(control["killed_mutants"], len(MUTATIONS))
        self.assertEqual(len(set(m.name for m in MUTATIONS)), 14)
        files = qualification["files"]
        with tempfile.TemporaryDirectory() as tmp:
            digests = set()
            for mutation in MUTATIONS:
                with self.subTest(mutation=mutation.name):
                    answer = materialize(mutation, REFERENCE, Path(tmp))
                    changed = [name for name in files if
                               (answer / name).read_bytes() != (REFERENCE / name).read_bytes()]
                    self.assertEqual(changed, [f"rtl/{mutation.filename}"])
                    source = (REFERENCE / changed[0]).read_text()
                    self.assertEqual(source.count(mutation.original), 1)
                    self.assertEqual((answer / changed[0]).read_text(),
                                     source.replace(mutation.original, mutation.replacement))
                    digests.add(source_hash(answer))
            self.assertEqual(len(digests), len(MUTATIONS))
        self.assertEqual(source_hash(REFERENCE), control["reference_sha256"])
