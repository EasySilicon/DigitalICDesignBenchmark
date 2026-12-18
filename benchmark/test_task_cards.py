"""Check the published interface against the fixed RTL fixtures, never candidate RTL."""
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "benchmark/tasks"
ZH = ("设计需求", "接口定义", "参数与编码约束", "RTL 资源限制", "仿真资源、时限、验收与评分规则")
EN = ("Design requirements", "Interface definition", "Parameters and encodings",
      "RTL resource limits", "Simulation resources, time limits, acceptance and scoring")


def reference_ports(task, top):
    """Read the simple ANSI headers of the nine fixed reference tops."""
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
        ports[name] = (direction, width, clock)
    return ports


def mac_ports():
    # test_t08_spec independently checks Appendix A against the supplied wrapper.
    text = (TASKS / "T08/task.md").read_text()
    clocks = {"system": "logic_clk", "TX": "tx_clk", "RX": "rx_clk"}
    entries = re.findall(r"### A\.\d+\. (\w+)\nPort ID: .*\nDirection: (\w+)\.\n"
                         r"Width: (\d+) bits?\.\nOwning domain: (\w+)\.", text)
    return {name: (direction[0].upper(), width, clocks[domain])
            for name, direction, width, domain in entries}


class TaskCardsTest(unittest.TestCase):
    def test_sections_ports_and_budget(self):
        manifest = yaml.safe_load((ROOT / "benchmark/manifest.yaml").read_text())
        fields = ["id", "title", "level_hypothesis", "origin", "time_limit_minutes"]
        for row in manifest["tasks"]:
            task = row["id"]
            directory = TASKS / task
            metadata = yaml.safe_load((directory / "task.yaml").read_text())
            self.assertEqual(list(metadata), fields)
            self.assertEqual(metadata, {key: row[key] for key in fields})
            top = {"T08": "mac_1g_repair", "T10": "npu_systolic_matmul_16x16"}.get(task, row["title"])
            expected = mac_ports() if task == "T08" else reference_ports(task, top)
            for filename in ("task.md", "README.en.md"):
                with self.subTest(task=task, filename=filename):
                    text = (directory / filename).read_text()
                    english = task == "T08" or filename == "README.en.md"
                    headings = EN if english else ZH
                    sections = re.split(r"^## (.+)\n", text, flags=re.M)
                    self.assertEqual(tuple(sections[1::2][:5]), headings)
                    _, interface, parameters, rtl, grading = sections[2::2][:5]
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
                    self.assertIn("\n| ", parameters)
                    self.assertTrue(rtl.strip())
                    for term in ("16 vCPU", "40 GiB", "100 GiB", "125", "50", "70",
                                 f"public_check.py {task} .",
                                 str(row["time_limit_minutes"]) + (" minutes" if english else " 分钟")):
                        self.assertIn(term, grading)

    def test_required_rtl_parameter_domains(self):
        for task, second, values in (("T02", "DEPTH", "3, 8, 16"), ("T04", "N", "4, 8"),
                                     ("T05", "DEPTH", "8, 16")):
            for name in ("task.md", "README.en.md"):
                text = (TASKS / task / name).read_text()
                self.assertIn("| `WIDTH` | 8, 32 |", text)
                self.assertIn(f"| `{second}` | {values} |", text)
