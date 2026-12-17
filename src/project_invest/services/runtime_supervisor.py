"""Restart only owned child processes, after confirmed termination, with bounded backoff."""

from time import monotonic
from project_invest.domain.models import utc_now


def owned_descendants(process):
    """Keep live children across reparenting, but retire exited or reused PIDs."""
    import psutil

    known = getattr(process, "_invest_descendants", {})
    current = {}
    if process.poll() is None and getattr(process, "pid", None):
        try:
            for child in psutil.Process(process.pid).children(recursive=True):
                current[(child.pid, child.create_time())] = child
        except psutil.NoSuchProcess:
            pass
    for identity, child in known.items():
        if identity not in current and child.is_running():
            current[identity] = child
    process._invest_descendants = current
    return list(current.values())


class ManagedProcess:
    def __init__(
        self, name, spawn, stop, stale_seconds=120, cycle_timeout_seconds=None
    ):
        self.name = name
        self.spawn = spawn
        self.stop_process = stop
        self.stale_seconds = stale_seconds
        self.cycle_timeout_seconds = cycle_timeout_seconds
        self.process = None
        self.started = 0.0
        self.started_at = None
        self.retry_at = 0.0
        self.failures = 0
        self.restarts = 0

    def start(self):
        self.process = self.spawn(self.restarts)
        self.started = monotonic()
        self.started_at = utc_now()

    def tick(self, status=None, monitor_available=True):
        if self.process is None:
            if monotonic() >= self.retry_at:
                try:
                    self.start()
                except Exception as exc:
                    self._schedule_retry(str(exc))
            return
        reason = None
        if self.process.poll() is None and getattr(self.process, "pid", None):
            owned_descendants(self.process)
        if self.process.poll() is not None:
            reason = f"process exited with code {self.process.returncode}"
        elif self.cycle_timeout_seconds and monitor_available:
            # Windows venv python.exe may be a redirector whose child runs Python.
            owned_pids = {getattr(self.process, "pid", None)} | {
                child.pid for child in getattr(self.process, "_invest_descendants", {}).values()
            }
            owned = (
                status is not None
                and status.process_id in owned_pids
                and status.heartbeat_at >= self.started_at
            )
            if not owned:
                if monotonic() - self.started > self.stale_seconds:
                    reason = "worker did not publish a current heartbeat"
            elif (utc_now() - status.heartbeat_at).total_seconds() > self.stale_seconds:
                reason = "worker heartbeat stopped"
            elif (
                status.cycle_started_at
                and (utc_now() - status.cycle_started_at).total_seconds()
                > self.cycle_timeout_seconds
            ):
                reason = "cycle exceeded its configured time limit"
        if reason:
            self.stop()  # Never spawn a replacement while the old process/tree is alive.
            self._schedule_retry(reason)
        elif monotonic() - self.started > 60:
            self.failures = 0

    def _schedule_retry(self, reason):
        self.failures += 1
        self.restarts += 1
        delay = min(60, 5 * 2 ** min(self.failures - 1, 4))
        self.retry_at = monotonic() + delay
        print(
            f"{self.name}: {reason}; restarting in {delay}s (restart {self.restarts}).",
            flush=True,
        )

    def stop(self):
        if self.process is not None:
            self.stop_process(self.process)
            if self.process.poll() is None:
                raise RuntimeError(
                    f"Cannot restart {self.name}: old process has not stopped"
                )
            self.process = None
