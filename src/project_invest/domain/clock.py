"""UTC shared by a paper stack. Its market-time anchor is local to one launcher run."""
import os
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from time import monotonic


CLOCK_FILE_ENV = "PROJECT_INVEST_RUN_CLOCK_FILE"


class RunClock:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.epoch = None
        self.read_after = 0.0

    def now(self):
        if self.path is None:
            return datetime.now(timezone.utc)
        tick = monotonic()
        if tick >= self.read_after:
            self.read_after = tick + 1
            try:
                epoch = float(self.path.read_text(encoding="ascii"))
                if isfinite(epoch):
                    datetime.fromtimestamp(epoch + tick, timezone.utc)
                    self.epoch = epoch
            except (OSError, ValueError, OverflowError):
                pass
        if self.epoch is None:
            return datetime.now(timezone.utc)
        return datetime.fromtimestamp(self.epoch + tick, timezone.utc)


run_clock = RunClock(os.getenv(CLOCK_FILE_ENV))


def utc_now() -> datetime:
    return run_clock.now()
