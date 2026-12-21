"""Check the published interface against the fixed RTL fixtures, never candidate RTL."""
import json
from pathlib import Path
import re
import unittest

import yaml

from benchmark.tasks.validate_spec import check_baseline, render_weights, score_tables
from evaluator.common.scoring import load_rules

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / "benchmark/tasks"
ZH = ("设计需求", "接口定义", "参数与编码约束", "RTL 资源限制", "验收与评分规则", "仿真资源与时限")
EN = ("Design requirements", "Interface definition", "Parameters and encodings",
      "RTL resource limits", "Acceptance and scoring", "Simulation resources and time limits")


def reference_ports(task, top):
    """Read the simple ANSI headers of the fixed top modules."""
    if task == "T08":
        source = (TASKS / task / "environment/starter/rtl/mac_1g_repair.sv").read_text()
        source = re.sub(r"//[^\n]*", "", source)
    else:
        source = next(path.read_text() for path in (ROOT / "evaluator/reference" / task).rglob("*.sv")
                      if f"module {top} " in path.read_text())
    header = re.search(rf"module {top}\s*(?:#\s*\(.*?\)\s*)?\((.*?)\);", source, re.S)[1]
    ports = {}
    for field in header.split(","):
        words = field.split()
        if len(words) > 1:
            direction = words[0][0].upper()
            dims = re.findall(r"\[([^:]+):0\]", "".join(words[2:-1]))
            width = " × ".join(str(int(d) + 1) if d.isdigit() else d.removesuffix("-1")
                               for d in dims) or "1"
        name = words[-1]
        clock = name.split("_")[0] + "_clk" if task == "T05" else "clk"
        if task == "T08":
            if name.startswith(("gmii_rx", "cfg_")) or name in {"rx_clk", "rx_rst", "rx_vlan_drop"}:
                clock = "rx_clk"
            elif name.startswith("gmii_tx") or name in {"tx_clk", "tx_rst"}:
                clock = "tx_clk"
            else:
                clock = "logic_clk"
        ports[name] = (direction, width, clock)
    return ports


class TaskCardsTest(unittest.TestCase):
    def test_sections_ports_and_budget(self):
        manifest = yaml.safe_load((ROOT / "benchmark/manifest.yaml").read_text())
        hardware = manifest["hardware_limit"]
        disk = f"{hardware['disk_gb']} GB"
        self.assertIn(disk, (ROOT / "benchmark/candidate-rules.md").read_text())
        fields = ["id", "title", "level_hypothesis", "origin", "time_limit_minutes"]
        for row in manifest["tasks"]:
            task = row["id"]
            directory = TASKS / task
            self.assertTrue(all(row.get(key) for key in fields))
            top = {"T08": "mac_1g_repair", "T10": "npu_systolic_matmul_16x16"}.get(task, row["title"])
            expected = reference_ports(task, top)
            specs = {"instruction.md", "instruction.zh-CN.md"}
            self.assertEqual({p.name for p in directory.glob("instruction*.md")}, specs)
            port_order = None
            for filename in sorted(specs):
                with self.subTest(task=task, filename=filename):
                    text = (directory / filename).read_text()
                    english = filename == "instruction.md"
                    headings = EN if english else ZH
                    sections = re.split(r"^## (.+)\n", text, flags=re.M)
                    self.assertEqual(tuple(sections[1::2][:6]), headings)
                    _, interface, parameters, rtl, grading, resources = sections[2::2][:6]
                    self.assertIn(f"`{top}`", interface)
                    lines = [line for line in interface.splitlines() if line.startswith("|")]
                    self.assertEqual(lines[0], "| Signal | I/O | Width (bits) | Clock domain | Description |"
                                     if english else "| 信号名 | I/O | 位宽（bit） | 时钟域 | 说明 |")
                    actual = {}
                    for line in lines[2:]:
                        name, io, width, domain, description = (
                            cell.strip().strip("`") for cell in line.strip("|").split("|"))
                        self.assertTrue(description)
                        self.assertNotIn(name, actual)
                        actual[name] = (io, width, domain)
                    self.assertEqual(actual, expected)
                    if port_order is None:
                        port_order = list(actual)
                    else:
                        self.assertEqual(list(actual), port_order)
                    self.assertIn("\n| ", parameters)
                    self.assertTrue(rtl.strip())
                    for term in ("125", "50", "70", f"public_check.py {task} ."):
                        self.assertIn(term, grading)
                    for term in (f"{hardware['vcpu']} vCPU", f"{hardware['ram_gib']} GiB", disk,
                                 str(row["time_limit_minutes"]) + (" minutes" if english else " 分钟")):
                        self.assertIn(term, resources)
                    self.assertNotIn(disk, grading)

    def test_reference_must_pass_each_seed_even_when_aggregate_passes(self):
        tasks = json.loads((ROOT / "benchmark/ppa-baselines.json").read_text())["tasks"]
        for task, row in tasks.items():
            with self.subTest(task=task):
                check_baseline(task, row, 0.95)
                row["per_seed"][0]["hold_worst_slack_ns"] = -0.01
                with self.assertRaisesRegex(SystemExit, task):
                    check_baseline(task, row, 0.95)

    def test_required_rtl_parameter_domains(self):
        for task, second, values in (("T02", "DEPTH", "3, 8, 16"), ("T04", "N", "4, 8"),
                                     ("T05", "DEPTH", "8, 16")):
            for name in ("instruction.md", "instruction.zh-CN.md"):
                text = (TASKS / task / name).read_text()
                self.assertIn("| `WIDTH` | 8, 32 |", text)
                self.assertIn(f"| `{second}` | {values} |", text)


class EnglishTaskSpecsTest(unittest.TestCase):
    def test_bilingual_tables_follow_scoring_groups_even_when_totals_match(self):
        rules = load_rules()
        score_tables(rules)
        items = rules["tasks"]["T01"]
        items[0]["points"] += 5
        items[1]["points"] -= 5
        with self.assertRaisesRegex(SystemExit, r"T01/instruction.zh-CN.md.*T01/instruction.md"):
            score_tables(rules)

    def test_weight_sync_matches_ids_and_rejects_incomplete_tables(self):
        header = "| ID | Test | Raw weight |\n| --- | --- | ---: |\n"
        row = "| B | second | F 10 |\n| A | first | F 20 |\n"
        weights = {"A": "F 10", "B": "F 20"}
        def render(body):
            return render_weights(header + body, "Raw weight", weights, Path("instruction.md"))
        self.assertEqual(render(row), header + "| B | second | F 20 |\n| A | first | F 10 |\n")
        for bad in ("", row + row, row.replace("| A |", "| C |")):
            with self.subTest(body=bad), self.assertRaises(SystemExit):
                render(bad)

    def test_acceptance_groups_and_common_delivery_are_present(self):
        groups = load_rules()["tasks"]
        group_id = re.compile(r"AC-\d+[AB]?|CPU-[A-Z]+(?:-[A-Z]+)?|MM-[A-Z0-9]+")
        headings = r"^(#+) (?:([A-G]\.R?\d+|\d+(?:\.\d+)?)\b)?"

        def table_ids(doc, ids):
            return [row for row in re.findall(r"^\| ([^|]+) \|", doc, re.M) if row in ids]

        for number in range(1, 11):
            task = f"T{number:02d}"
            with self.subTest(task=task):
                directory = TASKS / task
                spec = (directory / "instruction.md").read_text()
                original = (directory / "instruction.zh-CN.md").read_text()
                self.assertFalse(re.search(r"[\u4e00-\u9fff]", spec))
                ids = {", ".join(item["groups"]) for item in groups[task]}
                self.assertEqual(set(group_id.findall(spec)), set(group_id.findall(original)))
                self.assertCountEqual(table_ids(spec, ids), ids)
                self.assertEqual(table_ids(spec, ids), table_ids(original, ids))
                self.assertEqual(re.findall(headings, spec, re.M), re.findall(headings, original, re.M))
                self.assertIn("\n### 交付与评测\n", original)
                self.assertIn("\n### Delivery and evaluation\n", spec)
                resources = spec.split("## Simulation resources and time limits\n", 1)[1]
                self.assertIn("no token hard limit" if task == "T08" else "without a token budget", resources)
                self.assertIn("120 minutes" if task == "T10" else "60 minutes", resources)
                self.assertIn("40 minutes" if task == "T10" else "20 minutes", resources)

    def test_task_index_combines_english_then_chinese(self):
        index = (TASKS / "README.md").read_text()
        self.assertLess(index.index("## English"), index.index("## 中文"))
        self.assertFalse((TASKS / "README.en.md").exists())

    def test_t08_both_languages_include_the_full_acceptance_table(self):
        for name, heading in (("instruction.md", "Acceptance plan"), ("instruction.zh-CN.md", "分组验收")):
            spec = (TASKS / "T08" / name).read_text()
            self.assertEqual(spec.count(f"### {heading}\n"), 1)
            for group in load_rules()["tasks"]["T08"]:
                self.assertIn("| " + ", ".join(group["groups"]) + " |", spec)

    def test_cpu_and_systolic_timing_and_scoring_contracts_are_explicit(self):
        for name in ("instruction.md", "instruction.zh-CN.md"):
            with self.subTest(name=name):
                self.check_cpu_and_systolic_contracts(name)

    def check_cpu_and_systolic_contracts(self, name):
        cpu = (TASKS / "T09" / name).read_text()
        for term in ("n+4", "22/22", "11–21", "0–10", "port_timing_v1", "CPU-PIPE-LAT", "response_cycles+ready_delay"):
            self.assertIn(term, cpu)
        self.assertLess(cpu.index("response_cycles+ready_delay"), cpu.index("`rv32i_five_stage_cpu`"))
        systolic = (TASKS / "T10" / name).read_text()
        if name == "instruction.md":
            self.assertIn(f'up to {load_rules()["ppa_points"]} and 5 points', systolic)
            for term in ("7,200-second", "2,400-second", "32-cycle", "128-block",
                         "compilation timeout for **any** seed"):
                self.assertIn(term, systolic)
        else:
            for term in ("7,200 秒", "2,400 秒", "32 拍", "128 块", "任一种子确认发生功耗仿真编译超时"):
                self.assertIn(term, systolic)
        for term in ("306,304", "MM-SYSTOLIC", "γ(128)",
                     "public/matmul_oracle.py", "ST-MIX", "512", "ST-BP/RST",
                     "0,126,127,128,254,255", "exponent − bias − mantissa_bits",
                     "D_eff", "D_setup", "t/14400"):
            self.assertIn(term, systolic)

    def test_t10_bilingual_streams_modes_and_scoring_formula(self):
        def tables(doc):
            modes = re.findall(r"^\| (\d+ \| [^|]+ \| \d+ \| \d+ \| \d+) \|", doc, re.M)
            streams = re.findall(r"^\| (ST-[^ ]+) \|", doc, re.M)
            formula = doc.split("```text\n")[1].split("```")[0]
            return modes, streams, formula

        english = tables((TASKS / "T10/instruction.md").read_text())
        self.assertEqual(len(english[0]), 10)
        self.assertEqual(len(english[1]), 5)
        self.assertEqual(english, tables((TASKS / "T10/instruction.zh-CN.md").read_text()))


if __name__ == "__main__":
    unittest.main()
