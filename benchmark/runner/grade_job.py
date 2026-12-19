"""Crash-resilient host grading job.

The job process owns the physical-flow lock. If its parent controller dies, the
lock remains held until grading exits. A restarted controller may enqueue the
same request; after acquiring the lock it observes report.json and exits without
running the grader twice.
"""

from __future__ import annotations

import fcntl
import datetime as dt
import json
import math
import re
import os
from pathlib import Path
import subprocess
import sys
import uuid


STALE_GRADING_NAMES = {"delivery_sandbox", "delivery_replay", "delivery.json", "mapped",
                       "physical", "ppa", "functional_artifacts", "functional.json",
                       "functional_score.json", "score_input.json", "measurement.json",
                       "resource_usage.json"}
DELIVERY_ATTRIBUTION_PENDING = "delivery_attribution_pending"


def _qualified_resources(output: Path, weight: int) -> bool:
    try:
        value = json.loads((output / "resource_usage.json").read_text())
        return (isinstance(value, dict) and value.get("status") == "completed" and value.get("returncode") == 0
                and value.get("requested_cpu_weight") == weight
                and value["before"]["cpu_weight"] == weight
                and value["after"]["cpu_weight"] == weight
                and bool(value["before"]["cgroup"])
                and value["before"]["cgroup"] == value["after"]["cgroup"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _status(path: Path, phase: str, **fields: object) -> None:
    value = {"utc": dt.datetime.now(dt.timezone.utc).isoformat(),
             "pid": os.getpid(), "phase": phase, **fields}
    temporary = path.with_name(path.name + f".tmp-{os.getpid()}-{uuid.uuid4().hex}")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def _unique_fields(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate grading report field")
    return obj


def load_grade_report(path: Path) -> dict | None:
    """Check the fields consumed by the controller before accepting a cached job."""
    try:
        value = json.loads(path.read_text(), object_pairs_hook=_unique_fields)
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or not isinstance(value.get("status"), str):
        return None
    task = value.get("task_id")
    if not isinstance(task, str) or not re.fullmatch(r"T(?:0[1-9]|10)", task):
        return None
    if re.fullmatch(r"T[0-9]{2}", path.parent.name) and path.parent.name != task:
        return None
    if is_final_report(value):
        score = value.get("display_score")
        if type(score) not in (int, float) or (isinstance(score, float) and not math.isfinite(score)):
            return None
    return value if value["status"].strip() else None


def is_final_report(report: dict) -> bool:
    return report["status"] in {"scored", "scored_candidate_failure"}


def reusable_grade_report(path: Path, cpu_weight: int | None) -> dict | None:
    report = load_grade_report(path)
    if report is None or (cpu_weight is not None and not _qualified_resources(path.parent, cpu_weight)):
        return None
    if is_final_report(report) or report["status"] == DELIVERY_ATTRIBUTION_PENDING:
        return report
    return None


def _archive_stale_output(output: Path, request_path: Path,
                          request: dict[str, object]) -> Path:
    """Move an interrupted attempt aside before invoking a fresh grader."""
    archive_root = output.parent / "_attempts"
    archive_root.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = archive_root / f"{output.name}-{timestamp}-{uuid.uuid4().hex[:8]}"
    output.rename(archive)
    output.mkdir(parents=True)
    request_path.write_text(json.dumps(request, indent=2) + "\n")
    return archive


def run(request_path: Path) -> int:
    request = json.loads(request_path.read_text())
    allowed = {"command", "cwd", "driver_log", "lock", "report", "status", "pythonpath"}
    if set(request) - {"cpu_weight"} != allowed:
        raise ValueError("invalid grading request fields")
    cpu_weight = request.get("cpu_weight")
    if cpu_weight is not None and (type(cpu_weight) is not int or not 1 <= cpu_weight <= 10000):
        raise ValueError("invalid grading CPU weight")
    command = request["command"]
    if not isinstance(command, list) or not command or any(not isinstance(item, str) for item in command):
        raise ValueError("grading command must be an argv list")
    lock_path = Path(request["lock"])
    report = Path(request["report"])
    log = Path(request["driver_log"])
    status = Path(request["status"])
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    status.parent.mkdir(parents=True, exist_ok=True)
    output = report.parent
    _status(status, "waiting_for_global_lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = reusable_grade_report(report, cpu_weight)
        if existing is not None:
            phase = "skipped_existing_report" if is_final_report(existing) else DELIVERY_ATTRIBUTION_PENDING
            _status(status, phase, returncode=0)
            return 0
        stale_artifacts = any(child.name in STALE_GRADING_NAMES or child.name.startswith("seed")
                              for child in output.iterdir())
        archived = None
        if report.exists() or stale_artifacts:
            archived = _archive_stale_output(output, request_path, request)
            log.parent.mkdir(parents=True, exist_ok=True)
            status.parent.mkdir(parents=True, exist_ok=True)
        _status(status, "running_grader",
                archived_attempt=str(archived) if archived else None)
        if cpu_weight is not None:
            unit = "ic-bcmk-grade-" + uuid.uuid4().hex + ".scope"
            command = ["systemd-run", "--user", "--scope", "--quiet", "--unit=" + unit,
                       "--property=CPUWeight=" + str(cpu_weight),
                       sys.executable, str(Path(__file__).with_name("grade_resources.py")),
                       str(request_path.resolve())]
        with log.open("w") as stream:
            result = subprocess.run(command, cwd=request["cwd"], stdout=stream,
                                    stderr=subprocess.STDOUT,
                                    env=os.environ | {"PYTHONPATH": request["pythonpath"]})
        if result.returncode:
            if report.exists():
                report.rename(output / ("failed_report-" + uuid.uuid4().hex + ".json"))
            _status(status, "grader_failed", returncode=result.returncode)
            return result.returncode
        if cpu_weight is not None and not _qualified_resources(output, cpu_weight):
            if report.exists():
                report.rename(output / ("unqualified_report-" + uuid.uuid4().hex + ".json"))
            _status(status, "resource_attestation_failed", returncode=76)
            return 76
        if not report.is_file():
            _status(status, "missing_report", returncode=74)
            return 74
        value = load_grade_report(report)
        if value is not None and value["status"] == DELIVERY_ATTRIBUTION_PENDING:
            _status(status, DELIVERY_ATTRIBUTION_PENDING, returncode=0)
            return 0
        if value is None or not is_final_report(value):
            _status(status, "retryable_report", returncode=75)
            return 75
        _status(status, "complete", returncode=0)
        return 0


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: grade_job.py REQUEST.json")
    return run(Path(sys.argv[1]))


if __name__ == "__main__":
    raise SystemExit(main())
