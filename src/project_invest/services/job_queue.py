from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta
from uuid import uuid4

from project_invest.domain.clock import utc_now as _utc_now
from project_invest.domain.models import ResearchJob, ResearchJobStatus
from project_invest.storage.repositories import ResearchJobRepository
from project_invest.storage.operation_lock import OperationBusyError


class LocalResearchJobExecutor:
    """Single-concurrency, durable local executor for non-trading research cycles."""

    def __init__(
        self,
        storage: ResearchJobRepository,
        research_lab,
        poll_interval_seconds: int = 2,
        job_timeout_seconds: int = 1800,
        market_atlas=None,
        experiments=None,
    ) -> None:
        self.storage = storage
        self.research_lab = research_lab
        self.market_atlas = market_atlas
        self.experiments = experiments
        self.poll_interval_seconds = max(1, poll_interval_seconds)
        self.job_timeout_seconds = max(30, job_timeout_seconds)
        self.worker_id = f"local-job-executor-{uuid4().hex[:12]}"
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.current_job_id: str | None = None
        self.last_error: str | None = None
        self.last_success_at: datetime | None = None
        self._ownership = None

    async def start(self) -> None:
        if self._task is not None:
            return
        ownership = self.storage.exclusive_operation("research-executor")
        ownership.__enter__()
        try:
            self._recover_interrupted_jobs()
            if self.experiments:
                self.experiments.recover()
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            self._ownership = ownership
        except BaseException:
            ownership.__exit__(None, None, None)
            raise

    async def stop(self) -> None:
        self._stop_event.set()
        try:
            if self._task is not None:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
        finally:
            self._task = None
            if self._ownership is not None:
                self._ownership.__exit__(None, None, None)
                self._ownership = None

    def submit_research(self, symbols: list[str] | None = None, purpose: str = "On-demand research cycle", compute_mode: str | None = None) -> ResearchJob:
        if compute_mode not in {None, 'cpu', 'full-cpu', 'cuda'}:
            raise ValueError('Unsupported compute mode')
        job = ResearchJob(
            purpose=purpose[:240],
            execution_backend="local",
            experiment_config={"symbols": list(symbols or []), "execute_trades": False,
                **({"compute_mode": compute_mode} if compute_mode is not None else {})},
        )
        self.storage.create_job(job)
        return job

    def request_cancel(self, job_id: str) -> ResearchJob | None:
        job = self.storage.get_job(job_id)
        if job is None or job.status in {ResearchJobStatus.SUCCEEDED, ResearchJobStatus.FAILED, ResearchJobStatus.CANCELLED}:
            return job
        now = _utc_now()
        job.cancellation_requested_at = now
        job.updated_at = now
        if job.status == ResearchJobStatus.QUEUED:
            job.status = ResearchJobStatus.CANCELLED
            job.completed_at = now
        self.storage.update_job(job)
        if job.job_type == "experiment" and job.status == ResearchJobStatus.CANCELLED and self.experiments:
            self.experiments.finish(job.job_id, "cancelled", failure="Cancelled before execution")
        return job

    def recover_interrupted_jobs(self) -> None:
        """Mark prior-process running work failed; do not silently restart it."""
        with self.storage.exclusive_operation("research-executor"):
            self._recover_interrupted_jobs()

    def _recover_interrupted_jobs(self) -> None:
        for job in self.storage.list_jobs():
            if job.execution_backend != "local" or job.status != ResearchJobStatus.RUNNING:
                continue
            if job.job_type == "experiment" and self.experiments and self._restore_experiment_result(job):
                continue
            job.status = ResearchJobStatus.FAILED
            job.failure_reason = "Executor stopped before the job completed; manual resubmission is required."
            job.completed_at = _utc_now()
            job.updated_at = job.completed_at
            self.storage.update_job(job)

    def _restore_experiment_result(self, job: ResearchJob) -> bool:
        # The ledger commits before the queue. A crash between writes still leaves a durable outcome.
        try:
            attempt = self.experiments.get(job.job_id)
        except KeyError:
            return False
        status = ResearchJobStatus(attempt["status"])
        if status not in {ResearchJobStatus.SUCCEEDED, ResearchJobStatus.CANCELLED, ResearchJobStatus.FAILED}:
            return False
        job.status = status
        job.failure_reason = attempt["failure_reason"]
        job.completed_at = datetime.fromisoformat(attempt["completed_at"])
        job.updated_at = _utc_now()
        job.progress = attempt["progress"]
        if status == ResearchJobStatus.SUCCEEDED:
            job.result_reference = f"experiment-attempt:{job.job_id}"
        self.storage.update_job(job)
        return True

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                with self.storage.exclusive_operation("queued-work"):
                    job = self.storage.claim_next_job(self.worker_id)
                    if job is not None:
                        await self._execute(job)
                        continue
            except OperationBusyError:
                # The supervisor reserved an idle interval for a release switch.
                pass
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval_seconds)
            except asyncio.TimeoutError:
                continue

    async def _execute(self, job: ResearchJob) -> None:
        self.current_job_id = job.job_id
        heartbeat_task = asyncio.create_task(self._heartbeat(job.job_id))
        try:
            job.heartbeat_at = _utc_now()
            job.updated_at = job.heartbeat_at
            self.storage.update_job(job)
            symbols = job.experiment_config.get("symbols", [])
            if not isinstance(symbols, list) or not all(isinstance(item, str) for item in symbols):
                raise ValueError("Job symbols must be a list of strings.")
            if job.job_type == "experiment":
                if self.experiments is None:
                    raise ValueError("Experiment engine unavailable")
                reference = await asyncio.wait_for(self.experiments.run(job.job_id), timeout=self.job_timeout_seconds)
            elif job.job_type == "equity_ingestion":
                from project_invest.services.equity_history import ingest_equity
                reference = await asyncio.wait_for(ingest_equity(self.market_atlas, job.experiment_config), timeout=self.job_timeout_seconds)
            elif job.job_type == "crypto_ingestion":
                if self.market_atlas is None:
                    raise ValueError("Market Atlas is unavailable in this executor")
                reference = await asyncio.wait_for(self.market_atlas.ingest(job.experiment_config),
                                                   timeout=self.job_timeout_seconds)
            else:
                lab = self.research_lab
                if job.experiment_config.get('compute_mode'):
                    from project_invest.services.compute import allocated_cpus, cuda_info
                    mode = job.experiment_config['compute_mode']
                    if mode not in {'cpu','full-cpu','cuda'}:
                        raise ValueError('Unsupported compute mode')
                    if mode == 'cuda':
                        await asyncio.to_thread(cuda_info)
                    lab = copy.copy(lab)
                    lab.evolution_engine = copy.deepcopy(lab.evolution_engine)
                    lab.evolution_engine.compute_mode = mode
                    lab.evolution_engine.processes = allocated_cpus() if mode != 'cpu' else 1
                report = await asyncio.wait_for(
                    lab.run_cycle(symbols or None, execute_trades=False),
                    timeout=self.job_timeout_seconds,
                )
                if report.report_id is None:
                    raise ValueError("Research cycle returned without a saved report ID")
                reference = f"research-report:{report.report_id}"
            current = self.storage.get_job(job.job_id) or job
            now = _utc_now()
            current.heartbeat_at = now
            current.updated_at = now
            current.completed_at = now
            current.progress = 1.0
            current.result_reference = reference
            if current.cancellation_requested_at is not None:
                current.status = ResearchJobStatus.CANCELLED
                current.failure_reason = "Cancellation was requested while the non-interruptible research cycle was completing."
            else:
                current.status = ResearchJobStatus.SUCCEEDED
                self.last_success_at = now
            self.storage.update_job(current)
            self.last_error = None
        except asyncio.CancelledError:
            current = self.storage.get_job(job.job_id) or job
            current.status = ResearchJobStatus.FAILED
            current.failure_reason = "Executor stopped during execution; manual resubmission is required."
            current.completed_at = _utc_now()
            current.updated_at = current.completed_at
            self.storage.update_job(current)
            if current.job_type == "experiment" and self.experiments:
                self.experiments.finish(current.job_id, "failed", failure=current.failure_reason)
            raise
        except Exception as exc:
            current = self.storage.get_job(job.job_id) or job
            now = _utc_now()
            current.status = ResearchJobStatus.FAILED
            current.failure_reason = str(exc)[:500]
            current.completed_at = now
            current.heartbeat_at = now
            current.updated_at = now
            self.storage.update_job(current)
            self.last_error = current.failure_reason
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
            self.current_job_id = None

    async def _heartbeat(self, job_id: str) -> None:
        while True:
            await asyncio.sleep(5)
            job = self.storage.get_job(job_id)
            if job is None or job.status != ResearchJobStatus.RUNNING:
                return
            job.heartbeat_at = _utc_now()
            job.updated_at = job.heartbeat_at
            self.storage.update_job(job)


def summarize_jobs(storage: ResearchJobRepository, limit: int = 20) -> dict[str, object]:
    jobs = storage.list_jobs(limit=limit)
    now = _utc_now()
    counts = {status.value: 0 for status in ResearchJobStatus}
    for job in jobs:
        counts[job.status.value] += 1
    stale = [
        job.job_id
        for job in jobs
        if job.status == ResearchJobStatus.RUNNING
        and job.heartbeat_at is not None
        and now - job.heartbeat_at > timedelta(minutes=2)
    ]
    return {
        "counts": counts,
        "stale_job_ids": stale,
        "jobs": jobs,
        "note": "Interrupted running jobs are marked failed at executor startup and are never restarted automatically.",
    }
