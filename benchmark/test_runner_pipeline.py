import threading
import time
import unittest

from benchmark.runner.pipeline import DevelopmentGradingPipeline, PipelineError


class RunnerPipelineTest(unittest.TestCase):
    def test_development_error_is_not_reported_as_completion(self):
        events = []

        def develop(task):
            raise RuntimeError("candidate failed")

        def event(kind, **fields):
            events.append(kind)

        pipeline = DevelopmentGradingPipeline(("T01",), develop, lambda *_: None, event=event)
        with self.assertRaisesRegex(PipelineError, "candidate failed"):
            pipeline.run()
        self.assertEqual(events, ["DEVELOPMENT_ERROR"])

    def test_slow_grading_never_blocks_next_candidate_task(self):
        grade_started = threading.Event()
        release_grade = threading.Event()
        second_developed = threading.Event()
        timeline = []

        def develop(task):
            timeline.append(("develop", task))
            if task == "T02":
                second_developed.set()
            return task + "-submission"

        def grade(task, submission):
            timeline.append(("grade", task))
            if task == "T01":
                grade_started.set()
                self.assertTrue(release_grade.wait(2))

        pipeline = DevelopmentGradingPipeline(("T01", "T02"), develop, grade)
        worker = threading.Thread(target=pipeline.run)
        worker.start()
        self.assertTrue(grade_started.wait(1))
        self.assertTrue(second_developed.wait(1), "T02 was blocked by T01 grading")
        release_grade.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertLess(timeline.index(("develop", "T02")), timeline.index(("grade", "T02")))

    def test_grading_errors_are_recorded_and_later_submissions_still_grade(self):
        graded = []
        errors = []

        def grade(task, submission):
            if task in {"T07", "T09"}:
                raise RuntimeError(f"failure in {task}")
            graded.append(submission)

        def event(kind, **fields):
            if kind == "GRADING_ERROR":
                errors.append(fields["task"])

        pipeline = DevelopmentGradingPipeline(("T07", "T08", "T09", "T10"),
                                              lambda task: task, grade, event=event)
        with self.assertRaisesRegex(PipelineError, "failure in T07.*failure in T09"):
            pipeline.run()
        self.assertEqual(errors, ["T07", "T09"])
        self.assertEqual(graded, ["T08", "T10"])

    def test_grading_is_single_file_even_when_development_runs_ahead(self):
        active = 0
        peak = 0
        lock = threading.Lock()

        def develop(task):
            return task

        def grade(task, submission):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1

        DevelopmentGradingPipeline(range(6), develop, grade).run()
        self.assertEqual(peak, 1)


if __name__ == "__main__":
    unittest.main()
