"""Price-touch forecasts from completed, disjoint Binance spot windows."""
import asyncio
from collections import defaultdict
from datetime import timedelta
from math import floor, isfinite, log, log2, sqrt

from project_invest.domain.clock import utc_now
from project_invest.providers.base import MarketDataProviderError

WEEK_BARS = 7 * 24 * 12
BAR = timedelta(minutes=5)
MIN_WINDOWS = 30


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
            # Refresh only missing candles after startup. Verify the complete
            # joined series below, including the seam with the cached week.
            gap = bucket - cached[0] if cached else WEEK_BARS
            if not 0 < gap < WEEK_BARS:
                gap = WEEK_BARS
            bars = await self.provider.fetch_candles(symbol, "5m", gap)
            if gap < WEEK_BARS and len(bars) == gap:
                bars = cached[1][gap:] + bars
            # A request can straddle the exchange boundary while paging history.
            bucket = int(utc_now().timestamp()) // 300
            if not bars or bars[-1].timestamp.timestamp() != (bucket - 1) * 300:
                raise MarketDataProviderError("Waiting for the latest completed Binance five-minute candle.")
            # A short or malformed provider response must not poison the next
            # five minutes of checks. Only cache a complete, verified week.
            if len(_series(bars, symbol, bars[-1].timestamp + BAR)) != WEEK_BARS:
                raise MarketDataProviderError("Binance returned an incomplete week. Try again shortly.")
            self.cache[symbol] = bucket, bars
            return bars


def _volatility_groups(series, start, minutes):
    """Interpolate between adjacent log2 volatility bands using only the preceding hour."""
    squared = 0.0
    for stamp in range(start - 3600, start, 300):
        bar = series.get(stamp)
        if bar is None:
            return ()
        if minutes == 5:
            # Short reversals disappear from close-to-open returns. Give the
            # latest 15 minutes half the total weight for one-bar forecasts.
            weight = 2 if stamp >= start - 900 else 2 / 3
            squared += weight * (log(bar.high) - log(bar.low)) ** 2 / (4 * log(2))
        else:
            squared += (log(bar.close) - log(bar.open)) ** 2
    # One band per doubling of realized volatility, floored at one basis point.
    level = log2(max(1.0, 10000 * sqrt(squared)))
    lower = floor(level)
    fraction = level - lower
    return ((lower, 1 - fraction), (lower + 1, fraction))


class _TouchModel:
    def __init__(self):
        self.hits = 0
        self.count = 0
        self.by_band = defaultdict(float)
        self.hits_by_band = defaultdict(float)

    def probability(self, groups):
        # A half-count on each outcome avoids certainty from a finite sample.
        base = (self.hits + 0.5) / (self.count + 1)
        weight = sum(self.by_band[key] * w for key, w in groups)
        hits = sum(self.hits_by_band[key] * w for key, w in groups)
        # Pool sparse volatility bands with the unconditional rate.
        return (hits + 20 * base) / (weight + 20), weight

    def observe(self, groups, hit, *, delta=1):
        self.count += delta
        self.hits += hit * delta
        for key, weight in groups:
            self.by_band[key] += weight * delta
            self.hits_by_band[key] += weight * hit * delta


def _series(bars, symbol, as_of):
    series = {}
    earliest = int(as_of.timestamp()) // 300 * 300 - WEEK_BARS * 300
    for bar in bars:
        if bar.timestamp.utcoffset() is None:
            continue
        ts = bar.timestamp.timestamp()
        if (bar.symbol != symbol or bar.data_source != "binance_public_spot" or ts % 300
                or ts < earliest or bar.timestamp + BAR > as_of
                or not all(isfinite(p) and p > 0 for p in (bar.open, bar.high, bar.low, bar.close))
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high):
            continue
        if ts in series:
            raise MarketDataProviderError("Duplicate historical candle.")
        series[int(ts)] = bar
    return series


def target_frequency(bars, symbol, price, target, minutes, as_of, *, require_week=False, mode="touch"):
    if mode not in ("touch", "close"):
        raise ValueError("Unknown price event.")
    if minutes not in (5, 15, 30, 60) or as_of.utcoffset() is None:
        raise ValueError("Expected a supported horizon and timezone-aware reference.")
    if not all(isfinite(p) and p > 0 for p in (price, target)):
        raise ValueError("Expected finite positive prices.")
    series = _series(bars, symbol, as_of)
    if require_week and len(series) != WEEK_BARS:
        raise MarketDataProviderError("Complete seven-day Binance history is unavailable. Try again shortly.")
    width = minutes * 60
    model = _TouchModel()
    first = last = None
    score = baseline = 0.0
    ratio = target / price
    for start in sorted(k for k in series if k % width == 0):
        window = [series.get(stamp) for stamp in range(start, start + width, 300)]
        if any(bar is None for bar in window):
            continue
        opening = window[0].open
        if mode == "close":
            touched = window[-1].close / opening >= ratio
        elif target >= price:
            touched = max(bar.high for bar in window) / opening >= ratio
        else:
            touched = min(bar.low for bar in window) / opening <= ratio
        groups = _volatility_groups(series, start, minutes)
        if model.count >= MIN_WINDOWS:
            # Predict, score, then update. The outcome is never a predictor.
            estimate, _ = model.probability(groups)
            score += (estimate - touched) ** 2
            baseline += (model.hits / model.count - touched) ** 2
        model.observe(groups, touched)
        first = first or window[0].timestamp
        last = window[-1].timestamp + BAR
    if model.count < MIN_WINDOWS:
        raise MarketDataProviderError("Fewer than 30 complete historical windows are available.")
    completed_at = int(as_of.timestamp()) // 300 * 300
    probability, support = model.probability(_volatility_groups(series, completed_at, minutes))
    checked = model.count - MIN_WINDOWS
    method = "volatility" if support else "pooled"
    if target == price and mode == "touch":
        probability, method = 1.0, "already_reached"
    return {
        "symbol": symbol, "reference_price": price, "reference_at": as_of, "mode": mode,
        "expires_at": as_of + timedelta(minutes=minutes), "target": target, "horizon_minutes": minutes,
        "touches": model.hits, "samples": model.count, "touch_frequency": model.hits / model.count,
        "miss_frequency": (model.count - model.hits) / model.count,
        "history_start": first, "history_end": last, "history_source": "binance_public_spot",
        "forecast_method": method, "forecast_probability": probability, "forecast_miss_probability": 1 - probability,
        "volatility_match_weight": support,
        "validation": None if not checked or method == "already_reached" else {
            "samples": checked, "brier_score": score / checked, "baseline_brier_score": baseline / checked,
        },
    }
