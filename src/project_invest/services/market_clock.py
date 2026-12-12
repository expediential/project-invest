"""Calibrate the paper stack against two independent public HTTPS clocks."""
import asyncio
from contextlib import contextmanager
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, time

import httpx

from project_invest.domain import clock


async def verified_epoch(transport=None):
    async with httpx.AsyncClient(transport=transport, timeout=4, headers={"Cache-Control": "no-cache"}) as client:
        async def sample(url, key, divisor):
            sent = monotonic()
            response = await client.get(url)
            received = monotonic()
            response.raise_for_status()
            payload = response.json()
            if key == "unixtime":
                if not isinstance(payload, dict) or payload.get("error") != []:
                    raise ValueError("Kraken did not return a successful clock sample")
                payload = payload.get("result")
            value = payload.get(key) if isinstance(payload, dict) else None
            if (type(value) not in (int, float) or not isfinite(value) or value <= 0
                    or received - sent > 4 or float(response.headers.get("Age", 0)) > 0):
                raise ValueError("Unusable or cached market clock sample")
            # The timestamp was generated before the reply arrived. This lower
            # bound avoids treating an unfinished candle as closed in transit.
            return value / divisor - received

        binance = await sample("https://data-api.binance.vision/api/v3/time", "serverTime", 1000)
        def corroborate(other):
            if abs(binance - other) > 3:
                raise ValueError("Binance and the independent market clock disagree")
            return min(binance, other)

        try:
            return corroborate(await sample("https://api.exchange.coinbase.com/time", "epoch", 1))
        except (httpx.HTTPError, ValueError, OverflowError):
            return corroborate(await sample("https://api.kraken.com/0/public/Time", "unixtime", 1))


@contextmanager
def shared_market_clock(env, enabled):
    if not enabled:
        yield
        return
    previous = clock.run_clock
    with TemporaryDirectory(prefix="project-invest-clock-") as directory:
        path = Path(directory) / "utc"
        stop = Event()

        def refresh():
            try:
                epoch = asyncio.run(verified_epoch())
                pending = path.with_suffix(".new")
                pending.write_text(str(epoch), encoding="ascii")
                pending.replace(path)
            except (httpx.HTTPError, ValueError, OverflowError, OSError, KeyError) as exc:
                print(f"Market clock | Verification unavailable ({type(exc).__name__}). Retrying in 30s.", flush=True)
                return 30
            return 300

        delay = refresh()
        env[clock.CLOCK_FILE_ENV] = str(path)
        clock.run_clock = clock.RunClock(path)
        if path.exists():
            offset = clock.utc_now().timestamp() - time()
            print(f"Market clock | Binance UTC independently verified. Paper UTC offset from PC: {offset:+.1f}s.", flush=True)

        def resample():
            interval = delay
            while not stop.wait(interval):
                interval = refresh()

        thread = Thread(target=resample, name="paper-market-clock", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            env.pop(clock.CLOCK_FILE_ENV, None)
            clock.run_clock = previous
