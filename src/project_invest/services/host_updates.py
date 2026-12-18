"""Keep the parent alive across coordinated API, worker and viewer restarts."""
from contextlib import ExitStack
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from project_invest.services.releases import (
    CHANNEL, RESTART, UpdateError, checkout, child_env, release_python, stage, sync, verified,
)
from project_invest.storage.operation_lock import OperationBusyError

POLL_SECONDS = 300


def notice(message):
    print(f"Host updates | {message}", flush=True)


def _record_failure(revision, phase, exit_code):
    # A Windows launch window may close immediately on failure. Record only
    # supervisor metadata, never child output (which includes viewer logins).
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    detail = f"{revision[:12]} {phase} failed (exit {exit_code})"
    notice(detail)
    try:
        path = Path("runtime/last-host-failure.txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{timestamp} {detail}\n", encoding="utf-8")
    except OSError:
        notice("could not save the host failure report")


def update_channel():
    value = os.environ.get(CHANNEL)
    return Path(value) if value else None


def safe_to_replace(storage, locks):
    """Hold all three gates through the last child exit to prevent a check/start race."""
    try:
        with ExitStack() as acquired:
            for name in ("paper-trading", "research-cycle", "queued-work"):
                acquired.enter_context(storage.exclusive_operation(name))
            if any(job.status.value == "running" for job in storage.list_jobs()):
                return False
            locks.enter_context(acquired.pop_all())
            return True
    except OperationBusyError:
        return False
    except Exception:
        notice("cannot verify active work, deferring restart")
        return False


def request_restart(channel, storage, locks, statuses):
    if not (channel / "switch").exists():
        return False
    for name in ("research_worker", "trading_worker"):
        worker = statuses.get(name)
        if worker is None or worker.cycle_started_at is not None:
            return False
    return safe_to_replace(storage, locks)


class Release:
    def __init__(self, revision, source, folder=None, python=None):
        self.revision = revision
        self.source = source
        self.folder = folder
        self.python = str(python or sys.executable)

    def close(self):
        if self.folder:
            self.folder.cleanup()


def prepare(revision):
    directory = TemporaryDirectory(prefix="invest-release-", ignore_cleanup_errors=True)
    try:
        managed = os.getenv("INVEST_MANAGED_DEPS") in {"build", "shared"}
        python = release_python(revision) if managed else None
        source = stage(revision, Path(directory.name), python=python)
        return Release(revision, source, directory, python)
    except BaseException:
        directory.cleanup()
        raise


def _candidate(current, rejected, offline):
    if offline:
        checkout()
        sha = verified(current)
    else:
        sha = sync(current)
    if sha in (current, rejected):
        return None
    return prepare(sha)


def run_host(args, offline=False):
    """Supervise a private command channel. Never accept an update via HTTP."""
    from project_invest.runtime import _stop_process

    base = checkout()
    active = prepare(base)
    pending = None
    rejected = None
    child = None
    stopping = False
    channel = None

    def stop(*_):
        nonlocal stopping
        stopping = True
        if channel and channel.is_dir():
            (channel / "stop").touch()

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        cached = verified(base)
        if cached != base:
            try:
                pending = prepare(cached)
            except Exception as exc:
                # A shared environment can still be under construction. Retry
                # staging on the next poll, without restarting the active code.
                notice(str(exc) if isinstance(exc, UpdateError) else "cached release unavailable")
        while not stopping:
            trial = pending or active
            with TemporaryDirectory(prefix="invest-host-", ignore_cleanup_errors=True) as folder:
                channel = Path(folder)
                env = child_env(trial.source, channel, trial.revision)
                notice(f"starting {trial.revision[:10]} · {'shared checkout' if offline else 'GitHub main'}")
                try:
                    child = subprocess.Popen([trial.python, "-P", "-m", "project_invest", *args], env=env)
                except OSError:
                    if not pending:
                        raise
                    rejected = pending.revision
                    pending.close()
                    pending = None
                    notice("could not launch the new version, restoring the previous version")
                    continue
                ready = False
                timed_out = False
                started = time.monotonic()
                due = started
                while child.poll() is None and not stopping:
                    if not ready and (channel / "ready").exists():
                        ready = True
                        if pending:
                            active.close()
                            active, pending = pending, None
                        notice(f"online {active.revision[:10]}")
                    if not ready and pending and time.monotonic() - started > 120:
                        notice("new release did not become ready, requesting recovery")
                        timed_out = True
                        (channel / "stop").touch()
                        try:
                            child.wait(timeout=20)
                        except subprocess.TimeoutExpired:
                            _stop_process(child)
                        break
                    if ready and not pending and time.monotonic() >= due:
                        due = time.monotonic() + POLL_SECONDS
                        try:
                            pending = _candidate(active.revision, rejected, offline)
                            if pending:
                                notice(f"{pending.revision[:10]} staged, waiting for active work to finish")
                                (channel / "switch").touch()
                        except Exception as exc:
                            notice(str(exc) if isinstance(exc, UpdateError) else "update check failed, keeping current version")
                    time.sleep(1)
                if stopping:
                    break
                if not ready and pending:
                    phase = "startup timeout" if timed_out else "startup"
                    _record_failure(trial.revision, phase, child.returncode)
                    rejected = pending.revision
                    pending.close()
                    pending = None
                    notice("startup failed, returning to the last running code")
                    continue
                if child.returncode != RESTART or not pending:
                    if child.returncode:
                        phase = "handoff" if pending else ("running" if ready else "startup")
                        _record_failure(trial.revision, phase, child.returncode)
                    return child.returncode
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous)
        if child is not None and child.poll() is None:
            try:
                child.wait(timeout=10)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                _stop_process(child)
        if pending:
            pending.close()
        active.close()
    return 0
