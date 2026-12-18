"""Keep consolidated English task descriptions aligned with acceptance IDs."""
import re
import unittest
from pathlib import Path

from benchmark.validate_spec import render_weights, score_tables
from evaluator.score_run import load_rules

ROOT = Path(__file__).resolve().parent / "tasks"


class EnglishTaskReadmesTest(unittest.TestCase):
    def test_bilingual_tables_follow_scoring_groups_even_when_totals_match(self):
        rules = load_rules()
        score_tables(rules)
        items = rules["tasks"]["T01"]
        items[0]["points"] += 5
        items[1]["points"] -= 5
        with self.assertRaisesRegex(SystemExit, r"T01/acceptance.md.*T01/README.en.md"):
            score_tables(rules)

    def test_weight_sync_matches_ids_and_rejects_incomplete_tables(self):
        header = "| ID | Test | Raw weight |\n| --- | --- | ---: |\n"
        row = "| B | second | F 10 |\n| A | first | F 20 |\n"
        weights = {"A": "F 10", "B": "F 20"}
        def render(body):
            return render_weights(header + body, "Raw weight", weights, Path("task.md"))
        self.assertEqual(render(row), header + "| B | second | F 20 |\n| A | first | F 10 |\n")
        for bad in ("", row + row, row.replace("| A |", "| C |")):
            with self.subTest(body=bad), self.assertRaises(SystemExit):
                render(bad)

    def test_acceptance_groups_and_common_delivery_are_present(self):
        pattern = re.compile(r"AC-\d+[AB]?|CPU-[A-Z]+(?:-[A-Z]+)?|MM-[A-Z0-9]+")
        for number in range(1, 11):
            task = f"T{number:02d}"
            with self.subTest(task=task):
                directory = ROOT / task
                readme = (directory / "README.en.md").read_text()
                acceptance = (directory / "acceptance.md").read_text()
                self.assertFalse(re.search(r"[\u4e00-\u9fff]", readme))
                self.assertEqual(set(pattern.findall(acceptance)) - set(pattern.findall(readme)), set())
                self.assertIn("\n### Delivery and evaluation\n", readme)
                self.assertIn("without a token budget", readme)
                self.assertIn("120 minutes for T10", readme)
                self.assertIn("20 minutes for T01–T09 and 40 minutes for T10", readme)

    def test_task_index_combines_english_then_chinese(self):
        index = (ROOT / "README.md").read_text()
        self.assertLess(index.index("## English"), index.index("## 中文"))
        self.assertFalse((ROOT / "README.en.md").exists())

    def test_t08_retains_complete_english_specification_and_acceptance(self):
        directory = ROOT / "T08"
        readme = (directory / "README.en.md").read_text()
        readme = readme.replace("See the acceptance plan below for the functional-group point allocation.",
                                "See acceptance.md for the functional-group point allocation.")
        readme = readme.replace("dual-clock model specified in section 1.5 above.",
                                "dual-clock model specified in task.md section 1.5.")
        main, extra = readme.split("### Acceptance plan\n", 1)
        acceptance, extra = extra.split("### Delivery and evaluation\n", 1)
        appendix = "## Appendix A. Frozen port reference"
        self.assertEqual(main.rstrip() + "\n\n" + appendix + extra.split(appendix, 1)[1],
                         (directory / "task.md").read_text())
        self.assertEqual("# T08 acceptance\n\n" + acceptance.strip(),
                         (directory / "acceptance.md").read_text().strip())

    def test_cpu_and_systolic_timing_and_scoring_contracts_are_explicit(self):
        cpu = (ROOT / "T09/README.en.md").read_text()
        for term in ("n+4", "22/22", "11–21", "0–10", "response_cycles+ready_delay"):
            self.assertIn(term, cpu)
        systolic = (ROOT / "T10/README.en.md").read_text()
        self.assertIn(f'up to {load_rules()["ppa_points"]} and 5 points', systolic)
        for term in ("7,200-second", "2,400-second", "306,304", "MM-SYSTOLIC", "γ(128)",
                     "public/matmul_oracle.py", "ST-MIX", "512", "ST-BP/RST", "128-block",
                     "32-cycle", "0,126,127,128,254,255", "exponent − bias − mantissa_bits",
                     "compilation timeout for **any** seed", "D_eff", "D_setup", "t/14400"):
            self.assertIn(term, systolic)


if __name__ == "__main__":
    unittest.main()
