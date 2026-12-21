"""V1 task bindings. Functional stimuli are independent of physical layout seeds."""
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from typing import Callable

from evaluator.common.scoring import build_t10_score_input
from evaluator.physical.grading import routed, hybrid, mac_mapping, cpu_workload, vector_workload


@dataclass(frozen=True)
class Task:
    functional: Callable
    measure: Callable
    bind: Callable = lambda payload, report: payload
    qualified: Callable = lambda report: True


def standard(trial, *, seed):
    return import_module(f"evaluator.tasks.{trial.task}.check").run(trial.submission, seed)


def mac_groups(report):
    # Each scenario earns credit once, after all clock/seed variants passed.
    cases = {str(key): row for key, row in report["cases"].items()}
    return {group["id"]: {"cases_total": len(group["cases"]),
                          "cases_passed": sum(cases[str(case)]["passed"] for case in group["cases"])}
            for group in report["test_groups"]}


def mac(trial):
    from evaluator.tasks.T08.check import evaluate
    report = evaluate(trial.submission, trial.output / "functional.json")
    # The standalone judge emits a placeholder for every run on compile failure.
    if any(run.get("error") == "candidate compile failure"
           for case in report["cases"].values() for run in case["runs"]):
        raise RuntimeError("T08 compilation failed before simulation; attribution required")
    return dict(report, groups=mac_groups(report))


def cpu(trial):
    from evaluator.tasks.T09.check import evaluate
    return evaluate(trial.submission, 20260925)


def array(trial):
    from evaluator.tasks.T10.check import run
    return run(trial.submission, 20260925, trial.output / "functional_artifacts")


def strict_stream(report):
    from evaluator.physical.T10.scoring import functional_qualified
    return functional_qualified(report)


TASKS = {
    "T01": Task(partial(standard, seed=20260927), partial(routed, prepare=vector_workload)),
    **{f"T{i:02d}": Task(partial(standard, seed=20260928), routed) for i in range(2, 8)},
    "T08": Task(mac, partial(routed, prepare=mac_mapping)),
    "T09": Task(cpu, partial(routed, prepare=cpu_workload)),
    "T10": Task(array, hybrid, build_t10_score_input, strict_stream),
}
