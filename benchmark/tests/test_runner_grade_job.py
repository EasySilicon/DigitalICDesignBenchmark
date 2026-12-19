import json
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

from benchmark.runner.grade_job import reusable_grade_report, run
from benchmark.runner.grade_resources import execute, snapshot


class RunnerGradeJobTest(unittest.TestCase):
    def test_reuse_requires_a_valid_report_for_this_task(self):
        with tempfile.TemporaryDirectory() as temporary:
            report = Path(temporary) / "T08/report.json"
            report.parent.mkdir()
            valid = dict(task_id="T08", status="scored", display_score=0)
            for changes in (dict(task_id="T07"), dict(status="failed"), dict(display_score=False),
                            dict(display_score=None), dict(display_score=float("nan"))):
                report.write_text(json.dumps(valid | changes))
                self.assertIsNone(reusable_grade_report(report, None))
            report.write_text('{"task_id":"T08","status":"scored","display_score":0,"display_score":2}')
            self.assertIsNone(reusable_grade_report(report, None))
            report.write_text(json.dumps(valid))
            self.assertEqual(reusable_grade_report(report, None), valid)
            pending = dict(task_id="T08", status="delivery_attribution_pending")
            report.write_text(json.dumps(pending))
            self.assertEqual(reusable_grade_report(report, None), pending)

    def test_old_final_report_without_requested_resources_is_not_reused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root/'grading/T07'
            output.mkdir(parents=True)
            report = output/'report.json'
            original = '{"task_id":"T07","status":"scored","display_score":50}'
            report.write_text(original)
            request = output/'grade_job.json'
            request.write_text(json.dumps({'command':['grader'], 'cwd':str(root),
                'driver_log':str(output/'driver.log'),'lock':str(root/'evaluator.grade.lock'),
                'report':str(report),'status':str(output/'job_status.json'),
                'pythonpath':str(root),'cpu_weight':10000}))
            with patch('benchmark.runner.grade_job.subprocess.run',
                       return_value=subprocess.CompletedProcess([],17)) as execute:
                self.assertEqual(run(request),17)
            execute.assert_called_once()
            archives = list((root/'grading/_attempts').iterdir())
            self.assertEqual(len(archives),1)
            self.assertEqual((archives[0]/'report.json').read_text(),original)
            self.assertFalse(report.exists())

    def test_weighted_grader_cannot_publish_without_resource_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root/'report.json'
            request = root/'request.json'
            request.write_text(json.dumps({'command':['grader'], 'cwd':str(root),
                'driver_log':str(root/'driver.log'),'lock':str(root/'evaluator.grade.lock'),
                'report':str(report),'status':str(root/'job_status.json'),
                'pythonpath':str(root),'cpu_weight':10000}))
            def fake_success(*args, **kwargs):
                report.write_text('{"task_id":"T07","status":"scored","display_score":50}')
                return subprocess.CompletedProcess([],0)
            with patch('benchmark.runner.grade_job.subprocess.run', side_effect=fake_success):
                self.assertEqual(run(request),76)
            self.assertFalse(report.exists())
            self.assertEqual(len(list(root.glob('unqualified_report-*.json'))),1)

    def test_cpu_weight_uses_owned_scope_without_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = root / 'request.json'
            report = root / 'report.json'
            value = {'command': ['grader', 'T07'], 'cwd': str(root),
                'driver_log': str(root/'driver.log'), 'lock': str(root/'evaluator.grade.lock'),
                'report': str(report), 'status': str(root/'job_status.json'),
                'pythonpath': str(root), 'cpu_weight': 10000}
            request.write_text(json.dumps(value))
            with patch('benchmark.runner.grade_job.subprocess.run',
                       return_value=subprocess.CompletedProcess([], 17)) as execute:
                self.assertEqual(run(request), 17)
            command = execute.call_args.args[0]
            self.assertEqual(command[:4], ['systemd-run','--user','--scope','--quiet'])
            self.assertIn('--property=CPUWeight=10000', command)
            self.assertTrue(any(item.startswith('--unit=ic-bcmk-grade-') for item in command))
            self.assertIn('grade_resources.py', ' '.join(command))
            self.assertEqual(execute.call_count, 1)
            self.assertFalse(report.exists())
            self.assertEqual(json.loads((root/'job_status.json').read_text())['phase'], 'grader_failed')

    def test_duplicate_jobs_execute_grader_exactly_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "report.json"
            count = root / "count.txt"
            grader = root / "grader.py"
            grader.write_text(
                "import json,time\n"
                "from pathlib import Path\n"
                f"count=Path({str(count)!r}); report=Path({str(report)!r})\n"
                "n=int(count.read_text())+1 if count.exists() else 1\n"
                "count.write_text(str(n)); time.sleep(.1)\n"
                "report.write_text(json.dumps({'task_id':'T08','status':'scored','display_score':0}))\n")
            request = root / "request.json"
            request.write_text(json.dumps({
                "command": [sys.executable, str(grader)], "cwd": str(root),
                "driver_log": str(root / "driver.log"), "lock": str(root / "evaluator.grade.lock"),
                "report": str(report), "status": str(root / "job_status.json"),
                "pythonpath": str(root),
            }))
            results = []
            workers = [threading.Thread(target=lambda: results.append(run(request))) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()
            self.assertEqual(sorted(results), [0, 0])
            self.assertEqual(count.read_text(), "1")
            self.assertIn(json.loads((root / "job_status.json").read_text())["phase"],
                          {"complete", "skipped_existing_report"})

    def test_success_without_report_is_infrastructure_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = root / "request.json"
            request.write_text(json.dumps({
                "command": [sys.executable, "-c", "pass"], "cwd": str(root),
                "driver_log": str(root / "driver.log"), "lock": str(root / "evaluator.grade.lock"),
                "report": str(root / "missing.json"),
                "status": str(root / "job_status.json"), "pythonpath": str(root),
            }))
            self.assertEqual(run(request), 74)
            self.assertEqual(json.loads((root / "job_status.json").read_text())["phase"],
                             "missing_report")

    def test_retry_archives_interrupted_attempt_before_clean_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "grading" / "T08"
            output.mkdir(parents=True)
            (output / "delivery_sandbox").mkdir()
            (output / "report.json").write_text(json.dumps({
                "status": "infrastructure_or_candidate_attribution_pending",
            }))
            grader = root / "grader.py"
            grader.write_text(
                "import json\n"
                "from pathlib import Path\n"
                f"output=Path({str(output)!r})\n"
                "assert not (output/'delivery_sandbox').exists()\n"
                "(output/'report.json').write_text(json.dumps({'task_id':'T08','status':'scored','display_score':0}))\n")
            request = output / "grade_job.json"
            request.write_text(json.dumps({
                "command": [sys.executable, str(grader)], "cwd": str(root),
                "driver_log": str(output / "driver.log"),
                "lock": str(root / "evaluator.grade.lock"),
                "report": str(output / "report.json"),
                "status": str(output / "job_status.json"), "pythonpath": str(root),
            }))
            self.assertEqual(run(request), 0)
            self.assertEqual(json.loads((output / "report.json").read_text())["status"],
                             "scored")
            attempts = list((root / "grading" / "_attempts").iterdir())
            self.assertEqual(len(attempts), 1)
            self.assertTrue((attempts[0] / "delivery_sandbox").is_dir())

    def test_retryable_report_is_not_treated_as_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "report.json"
            grader = root / "grader.py"
            grader.write_text(
                "import json\n"
                "from pathlib import Path\n"
                f"Path({str(report)!r}).write_text(json.dumps({{'status':'infrastructure_pending'}}))\n")
            request = root / "grade_job.json"
            request.write_text(json.dumps({
                "command": [sys.executable, str(grader)], "cwd": str(root),
                "driver_log": str(root / "driver.log"), "lock": str(root / "evaluator.grade.lock"),
                "report": str(report), "status": str(root / "job_status.json"),
                "pythonpath": str(root),
            }))
            self.assertEqual(run(request), 75)
            self.assertEqual(json.loads((root / "job_status.json").read_text())["phase"],
                             "retryable_report")

    def test_nonzero_exit_cannot_leave_a_reusable_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "report.json"
            request = root / "request.json"
            request.write_text(json.dumps({
                "command": ["grader"], "cwd": str(root),
                "driver_log": str(root / "driver.log"), "lock": str(root / "evaluator.grade.lock"),
                "report": str(report), "status": str(root / "job_status.json"),
                "pythonpath": str(root),
            }))

            def failed_grader(*args, **kwargs):
                report.write_text('{"task_id":"T07","status":"scored","display_score":50}')
                return subprocess.CompletedProcess([], 17)

            with patch("benchmark.runner.grade_job.subprocess.run", side_effect=failed_grader):
                self.assertEqual(run(request), 17)
            self.assertFalse(report.exists())
            self.assertEqual(len(list(root.glob("failed_report-*.json"))), 1)


class GradingResourceTest(unittest.TestCase):
    def test_snapshot_reads_actual_scope_accounting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            group = root/'cpu/worker.scope'
            group.mkdir(parents=True)
            (root/'membership').write_text('0::/worker.scope\n')
            (group/'cpu.stat').write_text('usage_usec 4000000\nnr_throttled 2\nthrottled_usec 3000\n')
            (group/'cpu.weight').write_text('10000\n')
            (group/'cpu.max').write_text('max 100000\n')
            (group/'cpu.pressure').write_text('some avg10=0.00 total=123\n')
            result = snapshot(root/'cpu', root/'membership')
            self.assertEqual(result['cpu_weight'], 10000)
            self.assertEqual(result['usage_usec'], 4000000)
            self.assertEqual(result['nr_throttled'], 2)
            self.assertEqual(result['cgroup'], '/worker.scope')
            (root/'membership').write_text('0::/../outside\n')
            with self.assertRaises(ValueError):
                snapshot(root/'cpu', root/'membership')

    def test_weight_mismatch_refuses_to_start_grader(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch('benchmark.runner.grade_resources.snapshot', return_value={'cpu_weight':100}), \
                 patch('benchmark.runner.grade_resources.subprocess.run') as run:
                with self.assertRaisesRegex(RuntimeError, 'not applied'):
                    execute({'cpu_weight':10000}, Path(temporary)/'resource.json')
                run.assert_not_called()

    def test_success_and_tool_failure_preserve_actual_accounting(self):
        for code in (0, 9):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                request = {'command':['fake-grader'], 'cwd':str(root),
                           'pythonpath':str(root), 'cpu_weight':10000}
                with patch('benchmark.runner.grade_resources.snapshot', side_effect=[
                        {'cgroup':'/scope','cpu_weight':10000,'usage_usec':100},
                        {'cgroup':'/scope','cpu_weight':10000,'usage_usec':2000100}]), \
                     patch('benchmark.runner.grade_resources.subprocess.run',
                           return_value=subprocess.CompletedProcess([],code)) as run:
                    self.assertEqual(execute(request, root/'resource.json'), code)
                data = json.loads((root/'resource.json').read_text())
                self.assertEqual(data['status'], 'completed' if code==0 else 'grader_error')
                self.assertEqual(data['cpu_seconds'], 2.0)
                self.assertEqual(run.call_args.kwargs['env']['PYTHONPATH'], str(root))

    def test_launch_error_is_saved_and_propagated(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'resource.json'
            with patch('benchmark.runner.grade_resources.snapshot', side_effect=[
                    {'cgroup':'/scope','cpu_weight':10000,'usage_usec':0},
                    {'cgroup':'/scope','cpu_weight':10000,'usage_usec':1}]), \
                 patch('benchmark.runner.grade_resources.subprocess.run', side_effect=OSError('failed')):
                with self.assertRaises(OSError):
                    execute({'command':['missing'],'cwd':temporary,'pythonpath':temporary,
                             'cpu_weight':10000}, path)
            self.assertEqual(json.loads(path.read_text())['status'], 'infrastructure_error')

    def test_policy_change_invalidates_completed_work(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'resource.json'
            with patch('benchmark.runner.grade_resources.snapshot', side_effect=[
                    {'cgroup':'/scope','cpu_weight':10000,'usage_usec':0},
                    {'cgroup':'/scope','cpu_weight':100,'usage_usec':1}]), \
                 patch('benchmark.runner.grade_resources.subprocess.run',
                       return_value=subprocess.CompletedProcess([],0)):
                with self.assertRaisesRegex(RuntimeError, 'policy changed'):
                    execute({'command':['grader'],'cwd':temporary,'pythonpath':temporary,
                             'cpu_weight':10000}, path)
            self.assertEqual(json.loads(path.read_text())['status'], 'infrastructure_error')


if __name__ == "__main__":
    unittest.main()
