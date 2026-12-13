"""Historical touch frequencies from non-overlapping completed Binance spot windows."""
import asyncio
from datetime import timedelta
from math import isfinite

from project_invest.domain.clock import utc_now
from project_invest.providers.base import MarketDataProviderError


class TargetHistory:
    def __init__(self, provider):
        self.provider = provider
        self.cache = {}
        self.locks = {}

    async def candles(self, symbol):
        async with self.locks.setdefault(symbol, asyncio.Lock()):
            bucket = int(utc_now().timestamp()) // 300
            cached = self.cache.get(symbol)
            if cached and cached[0] == bucket:
                return cached[1]
            bars = await self.provider.fetch_candles(symbol, "5m", 2016)
            if not bars or int(bars[-1].timestamp.timestamp()) // 300 != bucket - 1:
                raise MarketDataProviderError("Waiting for the latest completed Binance five-minute candle.")
            self.cache[symbol] = bucket, bars
            return bars


def target_frequency(bars, symbol, price, target, minutes, as_of):
    step = minutes // 5
    width = minutes * 60
    series = {}
    for bar in bars:
        ts = bar.timestamp.timestamp()
        if (bar.symbol != symbol or bar.data_source != "binance_public_spot" or ts % 300
                or bar.timestamp + timedelta(minutes=5) > as_of
                or not all(isfinite(p) and p > 0 for p in (bar.open, bar.high, bar.low, bar.close))
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high):
            continue
        stamp = int(ts)
        if stamp in series:
            raise MarketDataProviderError("Duplicate historical candle.")
        series[stamp] = bar
    hits = samples = 0
    first = last = None
    for start in sorted(k for k in series if k % width == 0):
        window = [series.get(start + i * 300) for i in range(step)]
        if any(bar is None for bar in window):
            continue
        opening = window[0].open
        if target >= price:
            touched = max(bar.high for bar in window) / opening >= target / price
        else:
            touched = min(bar.low for bar in window) / opening <= target / price
        hits += int(touched)
        samples += 1
        first = first or window[0].timestamp
        last = window[-1].timestamp + timedelta(minutes=5)
    if samples < 30:
        raise MarketDataProviderError("Fewer than 30 complete historical windows are available.")
    return {"symbol": symbol, "reference_price": price, "reference_at": as_of,
            "target": target, "horizon_minutes": minutes, "touches": hits, "samples": samples,
            "touch_frequency": hits / samples, "miss_frequency": (samples - hits) / samples,
            "history_start": first, "history_end": last, "history_source": "binance_public_spot"}
