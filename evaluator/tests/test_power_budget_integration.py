"""Every current scoring/aggregation route must retain the compile deadline."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import evaluator.physical.aggregate as aggregation
import evaluator.tasks.T09.check as t09
from evaluator.physical.power_budget import POLICY_ID, TIMEOUT_STATUS, apply_to_scored_record
from evaluator.common.scoring import load_rules
from evaluator.tests.test_power_compile_budget import record


class PowerBudgetIntegrationTest(unittest.TestCase):
    def test_current_archive_missing_or_wrong_receipts_is_an_error_not_zero(self):
        current=dict(task_id='T01',functional_total=50,power_compile_policy=POLICY_ID,
                     candidate_source_sha256='source')
        for records in ([],[record('T02')],[record('T01')|{'candidate_source_sha256':'wrong'}]):
            with self.subTest(records=records),self.assertRaises(ValueError):
                apply_to_scored_record(dict(current,power_compile_records=records))
        old=dict(task_id='T01',ppa_score=35,scoring_policy='historical')
        self.assertEqual(apply_to_scored_record(old),old)

    def test_aggregate_binds_successful_receipts_and_rejects_swapped_seeds(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);pairs=[];rows=[]
            for seed in (11,29,47):
                power=root/f's{seed}/result.json';power.parent.mkdir()
                (power.parent/'power_compile.json').write_text(json.dumps(record('T01',seed,'completed',10)))
                pairs.append((root/f'route{seed}.json',power))
                rows.append(dict(layout_seed=seed,power_record=str(power)))
            with patch.object(aggregation,'source_hash',return_value='source'),patch.object(aggregation,'aggregate_routes',return_value={'per_seed':rows}):
                result=aggregation.aggregate('T01',root,pairs)
                self.assertEqual(result['power_compile_policy'],'power-compile-wall-1200s-v1')
                self.assertEqual(len(result['power_compile_records']),3)
                one=pairs[0][1].parent/'power_compile.json';two=pairs[1][1].parent/'power_compile.json'
                first,second=one.read_text(),two.read_text();one.write_text(second);two.write_text(first)
                with self.assertRaises(ValueError):aggregation.aggregate('T01',root,pairs)

    def test_timeout_aggregate_needs_no_nonexistent_power_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'power_compile.json').write_text(json.dumps(record('T03')))
            with patch.object(aggregation,'source_hash',return_value='source'),patch.object(aggregation,'aggregate_routes') as native:
                result=aggregation.aggregate('T03',root,[(root/'route.json',root/'result.json')])
            self.assertEqual(result['measurement_status'],TIMEOUT_STATUS)
            native.assert_not_called()

    def test_t09_current_entry_uses_budget_score(self):
        groups = {g: dict(cases_passed=item.get("required_cases_total", 1),
                          cases_total=item.get("required_cases_total", 1))
                  for item in load_rules()["tasks"]["T09"] for g in item["groups"]}
        with patch.object(t09, "source_hash", return_value="source"), \
                patch.object(t09, "evaluate", return_value={"groups": groups, "phase": "run"}):
            result = t09.run(Path("."), 1, 1, True, power_compile_records=[record("T09")],
                             candidate_delivery_error_count=1)["score"]
            self.assertEqual((result["functional_total"], result["ppa_score"], result["display_score"]),
                             (50, 0, 45))
            with self.assertRaises(ValueError):
                t09.run(Path("."), 1, 1, True, Path("missing"), Path("reference"))
