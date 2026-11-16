"""Process-owned locks: the OS releases ownership even after an abrupt exit."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import time


class OperationBusyError(RuntimeError):
    """Another process owns the requested operation."""


@contextmanager
def file_operation_lock(path: Path, timeout_seconds: float = 0):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the file: unlinking a locked inode allows a second owner on Unix.
    with path.open("a+b") as handle:
        if path.stat().st_size == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                if time.monotonic() >= deadline:
                    raise OperationBusyError(f"Another process is already running {path.stem}.") from exc
                time.sleep(.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
