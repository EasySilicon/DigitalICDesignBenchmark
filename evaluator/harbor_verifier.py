"""Host-side Harbor plugin for the V1 grader. No Docker socket in agent containers."""
import asyncio
import os
import signal
import sys

from harbor.models.verifier.result import VerifierResult
from harbor.verifier.base import BaseVerifier

from benchmark.runner.prepare_trial import ROOT
from evaluator.harbor_grade import submission_from_artifacts


class V1Verifier(BaseVerifier):
    def __init__(self, *, settings, elapsed, language, **kwargs):
        super().__init__(**kwargs)
        self.settings = settings
        self.elapsed = elapsed
        self.language = language

    async def verify(self):
        task = self.task.config.metadata["task_id"]
        paths = self.trial_paths
        submission = paths.trial_dir / "submission"
        submission_from_artifacts(task, paths.artifacts_dir, submission, self.language)
        out = paths.trial_dir / "grading"
        script = self.task.paths.tests_dir / "test.sh"
        with (paths.verifier_dir / "grade.log").open("x") as log:
            process = await asyncio.create_subprocess_exec(
                str(script), "--submission", str(submission), "--output", str(out),
                "--environment", self.settings, "--elapsed-seconds", str(self.elapsed),
                env=dict(os.environ, DICD_ROOT=str(ROOT), PYTHON=sys.executable),
                start_new_session=True, stdout=log, stderr=asyncio.subprocess.STDOUT)
            try:
                if await process.wait():
                    raise RuntimeError(f"V1 verification failed, see {log.name}")
            except asyncio.CancelledError:
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    await process.wait()
                raise
        reward = (out / "reward.txt").read_text()
        (paths.verifier_dir / "reward.txt").write_text(reward)
        return VerifierResult(rewards={"reward": float(reward)})
