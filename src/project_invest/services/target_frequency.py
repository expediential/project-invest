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
    def __init__(self, provider, *, minute_bars=False):
        self.provider = provider
        self.step = 60 if minute_bars else 300
        self.interval = "1m" if minute_bars else "5m"
        self.count = 7 * 86400 // self.step
        self.cache = {}
        self.locks = {}

    async def candles(self, symbol):
        async with self.locks.setdefault(symbol, asyncio.Lock()):
            bucket = int(utc_now().timestamp()) // self.step
            cached = self.cache.get(symbol)
            if cached and cached[0] == bucket:
                return cached[1]
            # Refresh only missing candles after startup. Verify the complete
            # joined series below, including the seam with the cached week.
            gap = bucket - cached[0] if cached else self.count
            if not 0 < gap < self.count:
                gap = self.count
            bars = await self.provider.fetch_candles(symbol, self.interval, gap)
            if gap < self.count and len(bars) == gap:
                bars = cached[1][gap:] + bars
            # A full week of minute bars takes several pages. If another
            # candle closed during the fetch, append it before validating.
            latest = int(utc_now().timestamp()) // self.step
            if (latest == bucket + 1 and len(bars) == self.count
                    and bars[-1].timestamp.timestamp() == (bucket - 1) * self.step):
                bars = bars[1:] + await self.provider.fetch_candles(symbol, self.interval, 1)
            bucket = int(utc_now().timestamp()) // self.step
            if not bars or bars[-1].timestamp.timestamp() != (bucket - 1) * self.step:
                raise MarketDataProviderError("Waiting for the latest completed Binance candle.")
            # A short or malformed provider response must not poison the next
            # five minutes of checks. Only cache a complete, verified week.
            end = bars[-1].timestamp + timedelta(seconds=self.step)
            if len(bars) != self.count or len(_series(bars, symbol, end, self.step)) != self.count:
                raise MarketDataProviderError("Binance returned an incomplete week. Try again shortly.")
            self.cache[symbol] = bucket, bars
            return bars


def _volatility_groups(series, start, minutes, step=300):
    """Interpolate between adjacent log2 volatility bands using only the preceding hour."""
    squared = 0.0
    for stamp in range(start - 3600, start, step):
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


def _prior_direction(series, start):
    bar = series.get(start - 300)
    return ((bar.close >= bar.open, 1),) if bar else ()


class _DirectionModel(_TouchModel):
    """Next-bar direction conditional on the last completed bar, shrunk toward even odds."""

    def probability(self, groups):
        if not groups:
            return .5, 0
        key = groups[0][0]
        support = self.by_band[key]
        return (self.hits_by_band[key] + 100) / (support + 200), support


def _series(bars, symbol, as_of, step=300):
    series = {}
    earliest = int(as_of.timestamp()) // step * step - WEEK_BARS * 300
    duration = timedelta(seconds=step)
    for bar in bars:
        if bar.timestamp.utcoffset() is None:
            continue
        ts = bar.timestamp.timestamp()
        if (bar.symbol != symbol or bar.data_source != "binance_public_spot" or ts % step
                or ts < earliest or bar.timestamp + duration > as_of
                or not all(isfinite(p) and p > 0 for p in (bar.open, bar.high, bar.low, bar.close))
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high):
            continue
        if ts in series:
            raise MarketDataProviderError("Duplicate historical candle.")
        series[int(ts)] = bar
    return series


def target_frequency(bars, symbol, price, target, minutes, as_of, *, require_week=False, mode="touch", start_at=None):
    if mode not in ("touch", "close"):
        raise ValueError("Unknown price event.")
    custom = start_at is not None
    if as_of.utcoffset() is None or (not custom and minutes not in (5, 15, 30, 60)):
        raise ValueError("Expected a supported horizon and timezone-aware reference.")
    step = 60 if custom else 300
    lead = 0
    if custom:
        if start_at.utcoffset() is None or start_at <= as_of or not 1 <= minutes <= 120:
            raise ValueError("Invalid forecast window.")
        lead = int(((start_at - as_of).total_seconds() + 30) // 60)
        if lead + minutes > 241:
            raise ValueError("Not enough complete windows for this lead time.")
    if not all(isfinite(p) and p > 0 for p in (price, target)):
        raise ValueError("Expected finite positive prices.")
    series = _series(bars, symbol, as_of, step)
    if require_week and len(series) != 7 * 86400 // step:
        raise MarketDataProviderError("Complete seven-day Binance history is unavailable. Try again shortly.")
    width = (lead + minutes) * 60
    direction = mode == "close" and minutes == 5 and target == price and not custom
    model = _DirectionModel() if direction else _TouchModel()

    def features(t):
        return _prior_direction(series, t) if direction else _volatility_groups(series, t, minutes, step)
    first = last = None
    score = baseline = 0.0
    ratio = target / price
    for start in sorted(k for k in series if k % width == 0):
        path = [series.get(stamp) for stamp in range(start, start + width, step)]
        if any(bar is None for bar in path):
            continue
        # The price move is relative to the origin, but only trades inside
        # the requested window count. A crossing during the lead is excluded.
        opening = path[0].open
        window = path[lead:]
        if mode == "close":
            touched = window[-1].close / opening >= ratio
        elif target >= price:
            touched = max(bar.high for bar in window) / opening >= ratio
        else:
            touched = min(bar.low for bar in window) / opening <= ratio
        groups = features(start)
        if model.count >= MIN_WINDOWS:
            # Predict, score, then update. The outcome is never a predictor.
            estimate, _ = model.probability(groups)
            score += (estimate - touched) ** 2
            baseline += .25 if direction else (model.hits / model.count - touched) ** 2
        model.observe(groups, touched)
        first = first or path[0].timestamp
        last = window[-1].timestamp + timedelta(seconds=step)
    if model.count < MIN_WINDOWS:
        raise MarketDataProviderError("Fewer than 30 complete historical windows are available.")
    completed_at = int(as_of.timestamp()) // step * step
    probability, support = model.probability(features(completed_at))
    checked = model.count - MIN_WINDOWS
    method = "volatility" if support else "pooled"
    if direction:
        method = "prior_direction"
    if target == price and mode == "touch" and not custom:
        probability, method = 1.0, "already_reached"
    return {
        "symbol": symbol, "reference_price": price, "reference_at": as_of, "mode": mode,
        "start_at": start_at, "lead_minutes": lead,
        "expires_at": (start_at or as_of) + timedelta(minutes=minutes), "target": target, "horizon_minutes": minutes,
        "touches": model.hits, "samples": model.count, "touch_frequency": model.hits / model.count,
        "miss_frequency": (model.count - model.hits) / model.count,
        "history_start": first, "history_end": last, "history_source": "binance_public_spot",
        "forecast_method": method, "forecast_probability": probability, "forecast_miss_probability": 1 - probability,
        "volatility_match_weight": support,
        "validation": None if not checked or method == "already_reached" else {
            "samples": checked, "brier_score": score / checked, "baseline_brier_score": baseline / checked,
        },
    }
