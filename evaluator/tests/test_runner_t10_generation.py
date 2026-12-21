"""Regression checks for T10 hidden MX overflow and cancellation vectors."""

import unittest
import json
import hashlib
from copy import deepcopy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from evaluator.tasks.T10.vectors import (Case, GROUP_COUNTS, LEGACY_GROUP_COUNTS, WIDTH, generate_cases,
                        cancellation_cases, parse_output)
from evaluator.tasks.T10.score_evidence import systolic_passed
from evaluator.tasks.T10.check import compile_hierarchical, stream_cases, functional_passed, simulate_stream
from benchmark.tasks.T10.environment.public.matmul_oracle import MAX_F32, dot_terms, expected_dot
from evaluator.common.scoring import load_rules, score_functional
from evaluator.tasks.T10.structure import _paths
from evaluator.tasks.T10.fast_oracle import check_output_fast
from evaluator.tasks.T10.vectors import check_output
from evaluator.tasks.T10.power_vectors import create, generate as generate_power_cases
from evaluator.tasks.T10.mutation import MUTATIONS, calibration_cases, materialize, witness


class StreamCpuLimitTest(unittest.TestCase):
    def test_waiting_does_not_consume_cpu_budget(self):
        result = simulate_stream([sys.executable, "-c", "import time; time.sleep(1.2); print('done')"],
                                 cpu_seconds=1)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "done")

    def test_cpu_limit_stops_busy_simulator_before_scoring(self):
        with self.assertRaisesRegex(ValueError, "exceeded 1 CPU second"):
            simulate_stream([sys.executable, "-c", "import signal; signal.alarm(30)\nwhile True: pass"],
                            cpu_seconds=1)

    def test_normal_simulation_failure_preserves_diagnostics(self):
        result = simulate_stream([sys.executable, "-c", "print('MM_END reason=input deadlock'); raise SystemExit(1)"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("input deadlock", result.stdout)


class T10ScaleGenerationTest(unittest.TestCase):
    def test_cancellation_supplement_has_stable_ids_and_correct_numeric_groups(self) -> None:
        from collections import Counter
        cases = cancellation_cases()
        self.assertEqual(len(cases), 64)
        self.assertEqual(len({case.case_id for case in cases}), 64)
        self.assertEqual(len({(c.mode,c.a,c.b,c.a_scale,c.b_scale) for c in cases}),64)
        self.assertEqual(Counter(case.group for case in cases),
                         {"MM-F16":16,"MM-MX8":32,"MM-MX4":16})
        for case in cases:
            self.assertEqual((case.pause,case.stall,case.reset_kind),(0,0,0))
            self.assertLess(max((case.a_scale>>(8*i))&255 for i in range(32)),255)

    def test_cancelled_overflow_requires_infinity_in_both_independent_oracles(self) -> None:
        for case in cancellation_cases():
            terms=dot_terms(list(case.a),list(case.b),case.a_scale,case.b_scale,case.mode,0,0)
            kind,exact,_=expected_dot(terms)
            identifier=case.case_id
            infinity=any(name in identifier for name in
                         ("same_beat_cancel","cross_beat_cancel","boundary_four","small_before_huge"))
            if not infinity:
                continue
            self.assertEqual(kind,"-inf" if identifier.endswith("negative") else "+inf")
            for lane in [0,0x7f7fffff,0xff7fffff]:
                rows=[sum(lane<<(64*c) for c in range(16))]*16
                args=(list(case.a),list(case.b),case.a_scale,case.b_scale,case.mode,rows)
                self.assertEqual(len(check_output(*args)),256)
                self.assertEqual(len(check_output_fast(*args)),256)
            lane=0xff800000 if exact<0 else 0x7f800000
            rows=[sum(lane<<(64*c) for c in range(16))]*16
            args=(list(case.a),list(case.b),case.a_scale,case.b_scale,case.mode,rows)
            self.assertEqual(check_output(*args),[])
            self.assertEqual(check_output_fast(*args),[])

    def test_supplement_does_not_change_legacy_vectors_or_mixed_stream_source(self) -> None:
        from collections import Counter
        for seed in (11,29,47):
            cases=generate_cases(seed)
            self.assertEqual(len(cases),1106)
            self.assertEqual(Counter(case.group for case in cases),GROUP_COUNTS)
            self.assertTrue(all(case.case_id is None for case in cases[:960]))
            stream,phases=stream_cases(seed)
            self.assertTrue(all(case.case_id is None for case,phase in zip(stream,phases) if phase==12))

    def test_completed_simulation_is_not_sufficient_for_functional_pass(self) -> None:
        report = {"phase": "run", "cases": 2752,
                  "structure": {"passed": True}, "reset_probe_passed": True,
                  "groups": {group: {"cases_passed": count, "cases_total": count}
                             for group, count in GROUP_COUNTS.items()},
                  "failures": [],
                  "stream_line": "MM_STREAM input_bubble_phases=00000000000000 finished=2752"}
        self.assertTrue(functional_passed(report))
        wrong_numeric = deepcopy(report)
        wrong_numeric["groups"]["MM-MX8"]["cases_passed"] -= 1
        wrong_reset = deepcopy(report)
        wrong_reset["reset_probe_passed"] = False
        partial = deepcopy(report)
        partial["stream_line"] = "MM_STREAM input_bubble_phases=00000000000000 finished=2751"
        bubble = deepcopy(report)
        bubble["stream_line"] = "MM_STREAM input_bubble_phases=00000000000001 finished=2752"
        structure = deepcopy(report)
        structure["structure"]["passed"] = False
        compile_failure = dict(report, phase="compile-failed")
        for rejected in (wrong_numeric, wrong_reset, partial, bubble, structure, compile_failure):
            self.assertFalse(functional_passed(rejected), rejected)

    def test_missing_and_ambiguous_forwarding_sites_are_rejected(self) -> None:
        mutation = next(row for row in MUTATIONS if row.name == "broken_a_forward")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rtl = root / "rtl"
            rtl.mkdir()
            (rtl / "files.f").write_text(mutation.filename + "\n")
            for copies in (0, 2):
                (rtl / mutation.filename).write_text(mutation.original * copies)
                with self.assertRaisesRegex(ValueError, "unique source anchor"):
                    materialize(mutation, root, root / "out")

    def test_focused_stream_exercises_every_group_and_fp4_steady_state(self) -> None:
        cases, phases = calibration_cases(20260925, focused=True)
        self.assertEqual({case.group for case in cases}, set(GROUP_COUNTS))
        self.assertEqual({case.mode for case in cases}, set(range(10)))
        self.assertGreater(phases.count(7) * WIDTH[6], 64)
        self.assertIn(11, phases)
        self.assertEqual(len(cases), len(phases))

    def test_mutation_requires_the_intended_failure(self) -> None:
        mutations = {m.name: m for m in MUTATIONS}
        result = {"phase": "run", "cases": 1, "reset_probe_passed": False,
                  "stream_line": "MM_STREAM input_bubble_phases=00000000000000 finished=1",
                  "structure": {"passed": False}, "log_tail": "",
                  "failures": [{"case": 0, "mode": 0, "errors": ["C[2][1] mismatch"]}]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertIsNone(witness(mutations["fp4_wrong_sign"], result, root))
            self.assertIsNotNone(witness(mutations["unsigned_int8"], result, root))
            for phase in ("compile-failed", "infrastructure", "simulation-failed"):
                self.assertIsNone(witness(mutations["unsigned_int8"], dict(result, phase=phase), root))
            reset = mutations["reset_leaks_results"]
            self.assertIsNone(witness(reset, result, root))
            log = root / "reset_simulation.log"
            log.write_text("simulation aborted")
            self.assertIsNone(witness(reset, result, root))
            log.write_text("output survived asynchronous reset")
            self.assertIsNotNone(witness(reset, result, root))

    def test_hierarchical_compile_retries_empty_verilator_trace_macro(self) -> None:
        command = ["verilator", "--binary", "--hierarchical", "--timing",
                   "--Mdir", "/tmp/t10_build", "source.sv"]
        first = subprocess.CompletedProcess(command, 1, "-DVM_TRACE=\n",
                                            "error: #if with no expression")
        second = subprocess.CompletedProcess(command, 0, "compiled", "")
        with patch("evaluator.tasks.T10.check.subprocess.run", side_effect=[first, second]) as run:
            result, build, transcript = compile_hierarchical(command, Path("/tmp/t10_build"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(build, Path("/tmp/t10_build_trace"))
        self.assertIn("--trace", run.call_args_list[1].args[0])
        self.assertIn("VERILATOR_EMPTY_VM_TRACE_RETRY", transcript)

    def test_automatic_mesh_topology(self) -> None:
        horizontal = {16 * row + col: 16 * row + col + 1
                      for row in range(16) for col in range(15)}
        self.assertEqual(len(_paths(horizontal)), 16)
        horizontal.pop(0)
        self.assertIsNone(_paths(horizontal))

    def test_automatic_structure_group_scores_without_review(self) -> None:
        groups = {group: {"cases_passed": count,
                          "cases_total": count}
                  for group, count in GROUP_COUNTS.items()}
        basic, edges, items = score_functional("T10", groups, load_rules())
        self.assertAlmostEqual(basic + edges, load_rules()["functional_total"])
        systolic = next(item for item in items if item["id"] == "P_SYSTOLIC")
        self.assertEqual(systolic["points"], systolic["possible_points"])


    def test_extreme_scales_cover_mixed_sign_cases(self) -> None:
        cases = generate_cases(20260925)
        counts = {0: 0, 254: 0, 255: 0}
        dense_extreme = 0
        for group in ("MM-MX8", "MM-MX4", "MM-CORNER"):
            subset = [case for case in cases if case.group == group]
            for index, case in enumerate(subset):
                if case.mode not in (7, 8, 9):
                    continue
                for bus in (case.a_scale, case.b_scale):
                    scales = [(bus >> (8 * block)) & 255 for block in range(32)]
                    for code in counts:
                        counts[code] += scales.count(code)
                    if index % 8 in (5, 6) and 254 in scales:
                        dense_extreme += 1
        for code in counts:
            self.assertGreater(counts[code], 0, code)
        self.assertGreater(dense_extreme, 0)

    def test_exact_dot_after_opposite_signed_term_overflow(self) -> None:
        case = generate_cases(20260925)[569]
        self.assertEqual((case.group, case.mode), ("MM-MX8", 8))
        terms = dot_terms(list(case.a), list(case.b), case.a_scale,
                          case.b_scale, case.mode, 1, 14)
        self.assertTrue(any(term > MAX_F32 for term in terms))
        self.assertTrue(any(term < -MAX_F32 for term in terms))
        self.assertEqual(expected_dot(terms)[0], "finite")

    def test_directed_mx_extremes(self) -> None:
        cases = generate_cases(20260925)
        for index in (568, 569, 664):
            case = cases[index]
            terms = dot_terms(list(case.a), list(case.b), case.a_scale,
                              case.b_scale, case.mode, 3, 4)
            self.assertTrue(any(term > MAX_F32 for term in terms))
            self.assertTrue(any(term < -MAX_F32 for term in terms))
            self.assertEqual(expected_dot(terms)[:2], ("finite", 1))
        for index in (570, 571, 665):
            case = cases[index]
            even = dot_terms(list(case.a), list(case.b), case.a_scale,
                             case.b_scale, case.mode, 0, 0)
            odd = dot_terms(list(case.a), list(case.b), case.a_scale,
                            case.b_scale, case.mode, 1, 0)
            self.assertEqual(expected_dot(even)[0], "finite")
            self.assertEqual(expected_dot(odd)[0], "+inf")
        case = cases[949]
        self.assertEqual(case.mode, 8)
        terms = dot_terms(list(case.a), list(case.b), case.a_scale,
                          case.b_scale, case.mode, 0, 0)
        self.assertEqual(expected_dot(terms)[0], "-inf")

    def test_protocol_group_also_requires_correct_data(self) -> None:
        case = generate_cases(20260925)[672]
        self.assertEqual(case.group, "MM-PROTO")
        log = "MM_CASE 0 1 1 1 16\n" + "".join(
            f"MM_ROW 0 {row} {0:0256x}\n" for row in range(16))
        with patch("evaluator.tasks.T10.vectors.check_output", return_value=["wrong C[0][0]"]):
            groups, _ = parse_output(log, [case], {"passed": True})
        self.assertEqual(groups["MM-PROTO"]["cases_passed"], 0)

    def test_stream_campaign_has_required_long_trains_and_backpressure(self) -> None:
        cases, phases = stream_cases(20260925)
        self.assertEqual(len(cases), 2898)
        self.assertEqual(len(phases), len(cases))
        self.assertEqual(phases.count(0), 1106)
        self.assertEqual(phases.count(11), 128)
        self.assertEqual(phases.count(12), 512)
        self.assertEqual(phases.count(13), 128)
        fp4_stall = [case for case, phase in zip(cases, phases) if phase == 13]
        self.assertEqual({case.mode for case in fp4_stall}, {9})
        self.assertNotEqual(fp4_stall[0].a[0] & 15,
                            (fp4_stall[0].a[0] >> (4*64)) & 15)
        self.assertNotEqual(fp4_stall[0].b[0] & 15,
                            (fp4_stall[0].b[0] >> 64) & 15)
        mixed = [case for case, phase in zip(cases, phases) if phase == 12]
        self.assertEqual([case.mode for case in mixed[:4]], [6, 2, 9, 1])
        self.assertEqual({case.mode for case in mixed}, set(range(10)))
        for mode in range(10):
            self.assertEqual(phases.count(mode + 1),
                             256 if mode in (6, 9) else 64)
            self.assertEqual({cases[i].mode for i, p in enumerate(phases)
                              if p == mode + 1}, {mode})

    def test_stream_timing_failure_invalidates_protocol_case(self) -> None:
        case = next(case for case in generate_cases(20260925)
                    if case.group == "MM-PROTO")
        log = "MM_CASE 0 1 0 1 16\n" + "".join(
            f"MM_ROW 0 {row} {0:0256x}\n" for row in range(16))
        with patch("evaluator.tasks.T10.vectors.check_output", return_value=[]):
            groups, _ = parse_output(log, [case], {"passed": True},
                                     require_timing=True)
        self.assertEqual(groups["MM-PROTO"]["cases_passed"], 0)

    def test_stream_evidence_preserves_arithmetic_failures_beyond_fifty(self) -> None:
        cases = [Case("MM-F16", 2, (), (), 0, 0, 0, 0, 0)] * 51
        log = "".join(f"MM_CASE {i} 1 1 1 16\n" + "".join(
            f"MM_ROW {i} {row} {0:0256x}\n" for row in range(16)) for i in range(51))
        groups, failures = parse_output(log, cases, {"passed": True},
                                        numeric_checker=lambda *_: ["numeric mismatch"])
        self.assertEqual([f["case"] for f in failures], list(range(51)))
        report = dict(task_id="T10", phase="run", structure={"passed": True},
                      reset_probe_passed=True, cases=52, failures=failures,
                      stream_line="MM_STREAM input_bubble_phases=00000000000000 finished=52",
                      groups={"MM-F16": groups["MM-F16"],
                              "MM-SYSTOLIC": {"cases_passed": 1, "cases_total": 1},
                              "MM-PROTO": {"cases_passed": 1, "cases_total": 1}})
        self.assertTrue(systolic_passed(report))
        failures[-1]["protocol"] = False
        self.assertFalse(systolic_passed(report))

    def test_partial_stream_report_survives_late_fatal(self) -> None:
        case = generate_cases(20260925)[0]
        log = "MM_CASE 0 1 1 1 16\n" + "".join(
            f"MM_ROW 0 {row} {0:0256x}\n" for row in range(16))
        log += "MM_STREAM input_bubble_phases=00000000000000 finished=1\n"
        log += "%Fatal: pre-backpressure phase did not drain\n"
        with patch("evaluator.tasks.T10.vectors.check_output", return_value=[]):
            groups, failures = parse_output(log, [case], {"passed": True},
                                             require_timing=True)
        self.assertEqual(groups["MM-INT"]["cases_passed"], 1)
        self.assertEqual(failures, [])

    def test_stream_testbench_reports_before_candidate_fatals(self) -> None:
        testbench = (Path(__file__).resolve().parents[1] / "hidden/T10/tb_hidden_T10_stream.sv").read_text()
        for message in ("invalid block start", "missing in_start at block boundary",
                        "unknown output tag", "input deadlock",
                        "pre-backpressure phase did not drain"):
            report = testbench.index(f'emit_report("{message}")')
            fatal = testbench.index(f'$fatal(1,"{message}', report)
            self.assertLess(report, fatal, message)

    def test_power_workload_samples_steady_state_for_every_mode(self) -> None:
        cases, phases = generate_power_cases(20260925)
        self.assertEqual(len(cases), 200)
        self.assertEqual(phases.count(11), 32)
        for mode in range(10):
            selected = [case for case, phase in zip(cases, phases)
                        if phase == mode + 1]
            self.assertEqual(len(selected) * WIDTH[mode], 128)
            self.assertEqual({case.mode for case in selected}, {mode})

    def test_power_workload_manifest_matches_scoring_baseline(self) -> None:
        baseline = Path(__file__).resolve().parents[2] / 'benchmark/ppa-baselines.json'
        expected = json.loads(baseline.read_text())['tasks']['T10']['workload_sha256']
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            create(output)
            self.assertEqual(hashlib.sha256((output / 'manifest.json').read_bytes()).hexdigest(), expected)

    def test_power_workload_all_output_points_are_finite(self) -> None:
        cases, _ = generate_power_cases(20260925)
        for case_index, case in enumerate(cases):
            for row in range(16):
                for col in range(16):
                    kind, _, _ = expected_dot(dot_terms(
                        list(case.a), list(case.b), case.a_scale,
                        case.b_scale, case.mode, row, col))
                    self.assertEqual(kind, "finite",
                                     (case_index, case.mode, row, col))


    def test_fast_exact_oracle_matches_fraction_oracle(self) -> None:
        cases = generate_cases(20260925)
        for index in (0, 128, 135, 256, 263, 384, 455, 512, 576, 583,
                      672, 679, 832, 949):
            case = cases[index]
            rows = [0] * 16
            args = (list(case.a), list(case.b), case.a_scale,
                    case.b_scale, case.mode, rows)
            slow = check_output(*args)
            fast = check_output_fast(*args)
            self.assertEqual({error.split(":")[0] for error in slow},
                             {error.split(":")[0] for error in fast}, index)


if __name__ == "__main__":
    unittest.main()
