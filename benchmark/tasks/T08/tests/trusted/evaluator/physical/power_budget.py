"""One wall-clock budget per seed for every task's power-simulation build."""
import datetime as dt
import hashlib
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time

DEFAULT_LIMIT_SECONDS = 1200
T10_LIMIT_SECONDS = 2400
DEFAULT_POLICY_ID = 'power-compile-wall-1200s-v1'
# Retain these exports for T10-only callers and historical receipt readers.
LIMIT_SECONDS = T10_LIMIT_SECONDS
POLICY_ID = 'power-compile-wall-2400s-v2'
POLICY_LIMITS = {DEFAULT_POLICY_ID: DEFAULT_LIMIT_SECONDS, POLICY_ID: T10_LIMIT_SECONDS}
TIMEOUT_STATUS = 'power_compile_timeout_zero'
TIMEOUT_EXIT_CODE = 124


class PowerCompileTimeout(TimeoutError):
    pass


def policy_id(task):
    if task not in {f'T{i:02d}' for i in range(1, 11)}:
        raise ValueError('unknown task for power compilation budget')
    return POLICY_ID if task == 'T10' else DEFAULT_POLICY_ID


def limit_seconds(task):
    return POLICY_LIMITS[policy_id(task)]


def records_policy(records):
    policies = {record.get('policy_id') for record in records}
    if len(policies) > 1:
        raise ValueError('power compilation receipts use different policies')
    return next(iter(policies), POLICY_ID)


def validate_records(records, source, task, *, require_complete=False):
    """Validate evaluator receipts once for live grading and archive replay."""
    if not isinstance(records, list):
        raise ValueError('power_compile_records must be a list')
    if any(not isinstance(record, dict) for record in records):
        raise ValueError('power compile receipt must be an object')
    records_policy(records)
    seeds = set()
    timed_out = False
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('power compile receipt must be an object')
        seed = record.get('layout_seed')
        elapsed = record.get('elapsed_seconds')
        limit = POLICY_LIMITS.get(record.get('policy_id'))
        if (type(seed) is not int or seed not in (11, 29, 47) or seed in seeds
                or limit is None or record.get('limit_seconds') != limit
                or record.get('task_id') != task or not source
                or record.get('candidate_source_sha256') != source
                or type(elapsed) not in (int, float)
                or not math.isfinite(elapsed) or elapsed < 0):
            raise ValueError('invalid/mismatched power compilation evidence')
        seeds.add(seed)
        if record.get('status') == 'timeout':
            validate_timeout(record, source, seed, task)
            timed_out = True
        elif record.get('status') != 'completed' or elapsed > limit:
            raise ValueError('compile error or invalid completion is not a timeout zero')
    if require_complete and not timed_out and seeds != {11, 29, 47}:
        raise ValueError('new PPA score requires three completed power compile budget records')
    return timed_out


def apply_to_scored_record(record, *, require_complete=False):
    """Keep archive regrading from reviving an automatically zeroed PPA score.

    Unmarked historical records retain their original policy. Current records
    must retain source-bound receipts even when no PPA measurement exists.
    """
    measurement = record.get('ppa_measurement') or {}
    records = record.get('power_compile_records', measurement.get('power_compile_records', []))
    marked = (record.get('power_compile_policy') in POLICY_LIMITS
              or measurement.get('power_compile_policy') in POLICY_LIMITS
              or any(policy in record.get('scoring_policy', '') for policy in POLICY_LIMITS)
              or record.get('ppa_status') == TIMEOUT_STATUS)
    if not records and not marked and not require_complete:
        return dict(record)
    source = record.get('candidate_source_sha256') or record.get('candidate_sha256') or record.get('source_sha256') or measurement.get('source_sha256')
    if measurement and measurement.get('source_sha256') != source:
        raise ValueError('power compilation and PPA candidate source differ')
    physical_records=record.get('physical_records',measurement.get('physical_records',[]))
    physical_timeouts=set()
    if physical_records:
        from evaluator.physical.budget import validate_records as validate_physical
        power_timeout=validate_records(records,source,record['task_id'])
        physical_timeouts=validate_physical(physical_records,source,record['task_id'],complete=not power_timeout)
    timed_out = validate_records(records, source, record['task_id'],
                                 require_complete=(require_complete or marked or bool(records)) and not physical_timeouts)
    if physical_timeouts and not timed_out and {r['layout_seed'] for r in records} != {11,29,47}-physical_timeouts:
        raise ValueError('retained physical seeds lack matching power compile evidence')
    if record.get('ppa_status') == TIMEOUT_STATUS and not timed_out:
        raise ValueError('timeout zero requires a matching timeout receipt')
    result = dict(record, power_compile_policy=records_policy(records), power_compile_records=records)
    if timed_out:
        before = result['functional_total']
        result.update(ppa_score=0, time_score=0, ppa_eligible=False,
                      ppa_rank_bucket=0, ppa_status=TIMEOUT_STATUS,
                      ppa_zero_reason=f"Power-simulation compilation exceeded the cumulative {POLICY_LIMITS[records_policy(records)]}-second per-seed wall-clock budget.",
                      display_score_before_candidate_penalty=before,
                      display_score=max(0.0, before-result.get('candidate_delivery_penalty', 0)))
    return result


def validate_timeout(record, source, seed, task='T10'):
    elapsed=record.get('elapsed_seconds')
    limit=POLICY_LIMITS.get(record.get('policy_id'))
    if (limit is None or record.get('limit_seconds') != limit
            or record.get('status') != 'timeout' or type(elapsed) not in (int,float)
            or not math.isfinite(elapsed) or elapsed < limit
            or record.get('task_id') != task or record.get('candidate_source_sha256') != source or record.get('layout_seed') != seed
            or record.get('process_group_terminated') is not True):
        raise ValueError('missing source-bound power compile timeout evidence')


def stop_group(process):
    """The compiler/make and its children share our newly created session."""
    try:os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:pass
    try:process.wait(timeout=2)
    except subprocess.TimeoutExpired:pass
    # A parent may exit before a compiler grandchild; always clean the group.
    try:os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:pass
    process.wait()


class CompileBudget:
    def __init__(self, output, source, seed, *, task='T10', seconds=None):
        selected_policy = policy_id(task)
        seconds = limit_seconds(task) if seconds is None else seconds
        if not math.isfinite(seconds) or seconds<=0:raise ValueError('invalid compile budget')
        self.output=Path(output);self.seconds=seconds
        self.record=dict(policy_id=selected_policy,limit_seconds=seconds,task_id=task,
            candidate_source_sha256=source,layout_seed=seed,commands=[])

    def __enter__(self):
        self.output.mkdir(parents=True,exist_ok=True)
        if (self.output/'power_compile.json').exists():
            raise ValueError('compile attempt already recorded; preserve it before an explicit retry')
        self.started=time.monotonic()
        self.record['started_utc']=dt.datetime.now(dt.timezone.utc).isoformat()
        return self

    def expired(self):
        self.record['process_group_terminated']=True
        raise PowerCompileTimeout(f'Power-simulation compilation exceeded {self.seconds} seconds')

    def run(self, command, log, cwd, **launch_options):
        command_started=time.monotonic()
        remaining=self.seconds-(time.monotonic()-self.started)
        if remaining<=0:self.expired()
        entry=dict(command=list(map(str,command)),log=str(log));self.record['commands'].append(entry)
        print('RUN',log,flush=True)
        with Path(log).open('w') as stream:
            process=subprocess.Popen(command,cwd=cwd,stdout=stream,stderr=subprocess.STDOUT,
                start_new_session=True,**launch_options)
            entry['process_group']=process.pid
            try:
                remaining=self.seconds-(time.monotonic()-self.started)
                if remaining<=0:
                    stop_group(process);self.expired()
                code=process.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                stop_group(process);entry['returncode']=process.returncode
                self.expired()
            except BaseException:
                stop_group(process)
                raise
            entry['returncode']=code
            if code:raise subprocess.CalledProcessError(code,command)
        if time.monotonic()-self.started>self.seconds:self.expired()
        return time.monotonic()-command_started

    def __exit__(self, kind, error, traceback):
        elapsed=time.monotonic()-self.started
        timeout=isinstance(error,PowerCompileTimeout) or (kind is None and elapsed>self.seconds)
        self.record.update(status='timeout' if timeout else 'completed' if kind is None else 'error',
            elapsed_seconds=elapsed,ended_utc=dt.datetime.now(dt.timezone.utc).isoformat())
        if timeout:self.record.update(process_group_terminated=True,ppa_score=0,time_score=0)
        for entry in self.record['commands']:
            path=Path(entry['log'])
            if path.is_file():
                payload=path.read_bytes()
                entry['log_artifact']=dict(path=str(path),bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest())
        (self.output/'power_compile.json').write_text(json.dumps(self.record,indent=2)+'\n')
        if timeout and kind is None:raise PowerCompileTimeout(f'Power-simulation compilation exceeded {self.seconds} seconds')
        return False


class ContinuedCompileBudget(CompileBudget):
    def __enter__(self):
        authorization=self.output/'compile_continuation.json'
        prior=None
        if authorization.exists():
            decision=json.loads(authorization.read_text())
            receipt=Path(decision['prior_receipt']['path'])
            if hashlib.sha256(receipt.read_bytes()).hexdigest()!=decision['prior_receipt']['sha256']:
                raise ValueError('prior compilation receipt changed')
            prior=json.loads(receipt.read_text())
            if (decision.get('reason')!='evaluator_unmeasured_parent_frontend'
                    or prior.get('status')!='error'
                    or not 0<=prior.get('elapsed_seconds',-1)<self.seconds
                    or any(prior.get(key)!=self.record[key] for key in
                           ('policy_id','limit_seconds','task_id','candidate_source_sha256','layout_seed'))):
                raise ValueError('invalid source-bound compilation continuation')
        result=super().__enter__()
        if prior is not None:
            self.started-=prior['elapsed_seconds']
            self.record.update(prior_elapsed_seconds=prior['elapsed_seconds'],
                               prior_compile_receipt=decision['prior_receipt'],
                               original_started_utc=prior['started_utc'])
            for entry in prior['commands']:
                entry=dict(entry)
                log=receipt.parent/Path(entry['log']).name
                if not log.is_file():raise ValueError('prior compilation log is missing')
                entry['log']=str(log)
                self.record['commands'].append(entry)
        return result
