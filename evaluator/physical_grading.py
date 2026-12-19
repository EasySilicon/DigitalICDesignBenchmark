"""Retain completed physical seeds and grade them with the existing PPA formula."""
from dataclasses import dataclass
import hashlib
import json
import shutil
import subprocess
import sys
import statistics
import uuid
from pathlib import Path

if __package__:
    from . import physical_budget, power_compile_budget
    from .ppa_aggregate import source_hash, expected_result_dir
    from .score_run import expected_ppa_parameters
else:
    import physical_budget
    import power_compile_budget
    from ppa_aggregate import source_hash, expected_result_dir
    from score_run import expected_ppa_parameters


def read_receipt(path, task, source, seed):
    record = json.loads(Path(path).read_text())
    physical_budget.validate_records([record], source, task, complete=False)
    if record['layout_seed'] != seed:
        raise ValueError('physical receipt belongs to another seed')
    return record


def single_pe_measurement(model, orfs, reference, physical_records):
    from grade_t10_candidate_ppa import seed_record, workload_parameters
    source = source_hash(model/'submission')
    timeouts = physical_budget.validate_records(physical_records, source, 'T10')
    seeds = [s for s in physical_budget.SEEDS if s not in timeouts]
    if not seeds:
        return None
    rows = [seed_record(model, s, orfs, reference) for s in seeds]
    measurement = dict(task_id='T10', measurement_scope='single_pe',
        measurement_status='three_seed_single_pe', source_sha256=source,
        workload_id=reference['workload_id'], workload_sha256=reference['workload_sha256'],
        workload_parameters=workload_parameters(model, reference),
        parameter_set=expected_ppa_parameters('T10'), routed=True, per_seed=rows,
        **{k: statistics.median(r[k] for r in rows) for k in
           ('area_um2', 'delay_ns', 'energy_per_op_pj', 'average_power_mw')},
        setup_worst_slack_ns=min(r['setup_worst_slack_ns'] for r in rows),
        hold_worst_slack_ns=min(r['hold_worst_slack_ns'] for r in rows),
        drc_violations=max(r['drc_violations'] for r in rows),
        annotation_fraction=min(r['annotation_fraction'] for r in rows))
    return physical_budget.attach(measurement, physical_records)


@dataclass
class Evidence:
    physical: list
    compilation: list
    measurement: dict | None = None
    confirmed_oom: bool = False

    def score_inputs(self, task, reference):
        inputs = dict(power_compile_records=self.compilation)
        if self.confirmed_oom:
            if self.measurement is not None or self.compilation:
                raise ValueError("unexpected power evidence after physical OOM")
            return inputs
        if not self.physical:
            raise ValueError("missing physical receipts")
        if self.measurement is None and not (all(r["status"] == "timeout" for r in self.physical)
                                             or any(r["status"] == "timeout" for r in self.compilation)):
            raise ValueError("missing PPA measurement without a confirmed timeout")
        inputs.update(physical_records=self.physical, physical_policy=physical_budget.policy_id(task))
        if self.measurement is not None:
            inputs.update(ppa_reference=reference, ppa_measurement=self.measurement)
        return inputs


def execute(command, log, timeout=None):
    with log.open("x") as stream:
        subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout, check=True)


def verify_workload(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"power workload changed: {path.name}")


def rtl_workload(trial, params):
    probe = trial.repo / "evaluator/hidden" / trial.task / f"{trial.task.lower()}_hidden_tb.sv"
    args = ["--seed", str(params["seed"]), "--testbench", probe]
    if "power_goal" in params:
        args.extend(["--power-goal", str(params["power_goal"])])
    return [], args


def vector_workload(trial, params):
    vectors = trial.output / "t01_power_vectors.mem"
    execute([sys.executable, trial.repo / "evaluator/make_t01_power_vectors.py", vectors],
            trial.output / "vectors.log")
    verify_workload(vectors, params["vectors_sha256"])
    _, args = rtl_workload(trial, params)
    return [], args + ["--vectors", vectors, "--case-count", str(params["case_count"])]


def cpu_workload(trial, params):
    elf = trial.repo / "evaluator/t09_data/programs/random/diff_mem_seed035_v0.elf"
    verify_workload(elf, params["elf_sha256"])
    return [], ["--seed", str(params["seed"]), "--elf", elf]


def mac_mapping(trial, params):
    from grade_t08_candidate_ppa import qualify_mapping

    def run(stage, command, timeout):
        execute(command, trial.output / (stage + ".log"), timeout)

    mapped = qualify_mapping(trial.submission, trial.output, run)
    return ["--t08-sram-mapping", mapped], ["--sram-route"]


def _route(trial, seed, source, directory, options):
    command = [sys.executable, trial.repo / "evaluator/route_with_slang.py", trial.task,
               trial.submission, "--orfs-root", trial.orfs_root,
               "--output-dir", directory, "--seed", str(seed), *options]
    try:
        execute(command, directory / "driver.log")
    except subprocess.CalledProcessError as error:
        if error.returncode != physical_budget.TIMEOUT_EXIT_CODE:
            raise
        record = read_receipt(directory / "physical_budget.json", trial.task, source, seed)
        if record["status"] != "timeout":
            raise
        return record
    record = read_receipt(directory / "physical_budget.json", trial.task, source, seed)
    if record["status"] != "completed":
        raise ValueError("physical receipt contradicts successful exit")
    return record


def _power(trial, seed, source, directory, route_path, options):
    route = json.loads(route_path.read_text())
    if route["exit_code"] != 0:
        raise RuntimeError("physical flow failed without a timeout receipt")
    command = [sys.executable, trial.repo / "evaluator/power_probe_with_budget.py",
               "--task", trial.task, "--candidate-source-sha256", source, "--layout-seed", str(seed),
               "--flow-result-dir", expected_result_dir(route["report"]), "--output-dir", directory,
               *options]
    if "--sram-route" in options:
        command.append(route_path)
    receipt = directory / "power_compile.json"
    try:
        execute(command, directory / "driver.log")
    except subprocess.CalledProcessError as error:
        if error.returncode != power_compile_budget.TIMEOUT_EXIT_CODE:
            raise
        record = json.loads(receipt.read_text())
        power_compile_budget.validate_timeout(record, source, seed, trial.task)
        return record
    record = json.loads(receipt.read_text())
    if record["status"] != "completed" or record["layout_seed"] != seed:
        raise ValueError("power receipt does not match the completed seed")
    return record


def routed(trial, reference, source, functional, *, prepare=rtl_workload):
    """Use one routed-design flow with task-specific mapping and stimulus inputs."""
    from aggregate_with_power_budget import aggregate
    route_args, power_args = prepare(trial, reference["workload_parameters"])
    evidence = Evidence([], [])
    pairs = []
    for seed in trial.seeds:
        directory = trial.output / f"seed{seed}"
        route, power = directory / "route", directory / "power"
        route.mkdir(parents=True)
        record = _route(trial, seed, source, route, route_args)
        evidence.physical.append(record)
        if record["status"] == "timeout":
            continue
        power.mkdir()
        record = _power(trial, seed, source, power, route / "result.json", power_args)
        evidence.compilation.append(record)
        if record["status"] == "timeout":
            return evidence
        pairs.append((route / "result.json", power / "result.json"))
    if pairs:
        evidence.measurement = aggregate(trial.task, trial.submission, pairs, physical_records=evidence.physical)
        physical_budget.save(trial.output / "measurement.json", evidence.measurement)
    return evidence


def hybrid(trial, reference, source, functional):
    """T10 v16 uses PE routes and complete-design activity, under the parent grade lock."""
    from t10_candidate_physical import artifact
    from t10_physical_with_slang import physical
    from t10_hybrid_ppa import artifact as binding

    work = trial.output / "physical"
    # Each attempt needs its own ORFS variant, even for identical submissions.
    label = "candidate_" + uuid.uuid4().hex[:12]
    model = work / label
    shutil.copytree(trial.submission / "rtl", model / "submission/rtl", symlinks=True)
    if source_hash(model / "submission") != source:
        raise ValueError("T10 physical copy changed")
    structure = dict(functional["structure"], candidate_source_sha256=source,
                     checker_sha256=hashlib.sha256((trial.repo / "evaluator/t10_structure_check.py").read_bytes()).hexdigest())
    physical_budget.save(model / "structure.json", structure)
    item = dict(model=label, source_sha256=source, submission=model / "submission",
                pe=structure["pe_module"], structure=artifact(model / "structure.json"))
    evidence = Evidence([], [])
    for seed in trial.seeds:
        result, runtime = physical(item, seed, work, trial.orfs_root)
        if result["exit_code"] and runtime.get("confirmed") and runtime.get("systemd_result") == "oom-kill":
            evidence.confirmed_oom = True
            return evidence
        receipt = read_receipt(model / f"seed{seed}/physical_budget.json", trial.task, source, seed)
        evidence.physical.append(receipt)
        expected = physical_budget.TIMEOUT_EXIT_CODE if receipt["status"] == "timeout" else 0
        if result["exit_code"] != expected:
            raise RuntimeError("T10 physical failure without matching budget evidence")
    if all(record["status"] == "timeout" for record in evidence.physical):
        return evidence
    job = dict(label=label, model_dir=str(model), source_sha256=source,
               functional_report=binding(trial.output / "functional.json"))
    _hybrid_power(trial, job, evidence)
    return evidence


def _hybrid_power(trial, job, evidence):
    from run_t10_candidate_40g import POLICY
    directory = trial.output / "ppa"
    directory.mkdir()
    compiler = trial.t10_compiler_root
    request = directory / "worker_request.json"
    physical_budget.save(request, dict(job=job, output=str(directory),
                         compiler_root=str(compiler) if compiler else None,
                         orfs=str(trial.orfs_root), grade_lock=str(directory / "worker.lock")))
    command = ["systemd-run", "--user", "--scope", "-p", f"MemoryMax={POLICY['memory_max_bytes']}",
               "-p", "MemorySwapMax=infinity", "-p", f"CPUQuota={POLICY['cpu_threads'] * 100}%", sys.executable,
               trial.repo / "evaluator/t10_hybrid_scheduler.py", "--worker", request]
    with (directory / "worker.log").open("x") as stream:
        child = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT)
    evidence.compilation = [json.loads(path.read_text()) for path in
                            sorted(directory.glob("gate/activity_seed*/power_compile.json"))]
    if child.returncode == power_compile_budget.TIMEOUT_EXIT_CODE:
        timeouts = [r for r in evidence.compilation if r["status"] == "timeout"]
        if len(timeouts) != 1:
            raise ValueError("T10 worker timeout lacks unique compilation evidence")
        power_compile_budget.validate_timeout(timeouts[0], job["source_sha256"], timeouts[0]["layout_seed"])
        return
    child.check_returncode()
    evidence.measurement = json.loads((directory / "measurement.json").read_text())
