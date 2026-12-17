"""Replay prespecified price targets on 28 days of archived five-minute Binance candles."""
import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from statistics import fmean

from pydantic import TypeAdapter

from project_invest.domain.instruments import HistoricalBar
from project_invest.domain.models import Candle
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.services.target_frequency import (
    BAR, WEEK_BARS, _DirectionModel, _TouchModel, _prior_direction, _volatility_groups, target_frequency,
)
from project_invest.services.target_memory import calibrate


def replay(bars, symbol, *, five_only=False, learning=False, direction=False):
    if len(bars) != 4 * WEEK_BARS or any(
        left.available_at != right.open_time or left.available_at - left.open_time != BAR
        for left, right in zip(bars, bars[1:])
    ) or bars[-1].available_at - bars[-1].open_time != BAR:
        raise ValueError("Replay needs exactly four uninterrupted weeks of five-minute candles.")
    if five_only or learning or direction:
        yield from replay_five(bars, learning=learning, direction=direction)
        return
    candles = [Candle(symbol=symbol, timestamp=b.open_time, data_source=BinanceSpotProvider.name,
                      open=b.open, high=b.high, low=b.low, close=b.close, volume=b.volume) for b in bars]
    # Sample every six hours. Every forecast sees only the preceding seven days.
    for i in range(WEEK_BARS, len(candles), 72):
        origin = candles[i]
        history = candles[i-WEEK_BARS:i]
        for minutes in (5, 15, 30, 60):
            future = candles[i:i+minutes//5]
            for bps in (-50, -20, 20, 50):
                target = origin.open * (1 + bps / 10000)
                result = target_frequency(history, symbol, origin.open, target, minutes, origin.timestamp)
                hit = (max(b.high for b in future) >= target if bps > 0
                       else min(b.low for b in future) <= target)
                yield minutes, (result["forecast_probability"] - hit)**2, (result["touch_frequency"] - hit)**2


def replay_five(bars, *, learning=False, direction=False):
    """Compare every five-minute origin to the previous open-close estimator."""
    series = {int(b.open_time.timestamp()): b for b in bars}
    # The longer horizons retain the old feature. Both use identical five-minute labels.
    features = ([[_prior_direction(series, t) for t in series]] if direction else
                [[_volatility_groups(series, t, horizon) for t in series] for horizon in (5, 15)])
    checks = []
    for bps in ((0,) if direction else (-50, -20, -10, 10, 20, 50)):
        ratio = 1 + bps / 10000
        if direction:
            hits = [b.close >= b.open for b in bars]
        else:
            hits = [b.high / b.open >= ratio if bps > 0 else b.low / b.open <= ratio for b in bars]
        models = [_DirectionModel()] if direction else [_TouchModel(), _TouchModel()]
        for i, hit in enumerate(hits):
            estimates = []
            for model, groups in zip(models, features, strict=True):
                if i >= WEEK_BARS:
                    p, _ = model.probability(groups[i])
                    estimates.append(p)
                    # As the week slides, remove one outcome and strip the
                    # context of the bar whose preceding hour just became partial.
                    leaving = i - WEEK_BARS
                    model.observe((), hits[leaving], delta=-1)
                    edge = leaving + (1 if direction else 12)
                    model.observe(groups[edge], hits[edge], delta=-1)
                    model.observe((), hits[edge])
                model.observe(groups[i], hit)
            if not estimates:
                continue
            if direction:
                # The immediately preceding check is still awaiting settlement.
                p = estimates[0]
                forecast, candidate, _ = calibrate(p, checks[-201:-1], direction=True)
                yield 5, (forecast - hit)**2, (.5 - hit)**2
                checks.append({"base": p, "candidate": candidate, "hit": hit})
            elif not learning:
                yield 5, (estimates[0] - hit)**2, (estimates[1] - hit)**2
            elif i % 2 == 0 and abs(bps) == (10, 20, 50)[i//2 % 3]:
                # One check per direction every ten minutes. Leave the next
                # five minutes for settlement before using that outcome.
                checks.append((i, bps > 0, estimates[0], hit))
    if direction:
        return
    by_direction = defaultdict(list)
    for _, upward, p, hit in sorted(checks):
        rows = by_direction[upward]
        forecast, candidate, _ = calibrate(p, rows[-200:])
        yield 5, (forecast - hit)**2, (p - hit)**2
        rows.append({"base": p, "candidate": candidate, "hit": hit})


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2026-11-01", help="First UTC date, YYYY-MM-DD")
    parser.add_argument("--cache", type=Path, help="Read verified provider history saved by this script")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--five-only", action="store_true", help="Replay every five minutes against the previous estimator")
    mode.add_argument("--learning", action="store_true", help="Compare forward calibration to the five-minute base")
    mode.add_argument("--direction", action="store_true", help="Compare five-minute close direction to 50/50")
    args = parser.parse_args()
    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = start + timedelta(days=28)
    provider = BinanceSpotProvider()
    scores = defaultdict(list)
    for base in ("BTC", "ETH", "SOL"):
        symbol = base + "/USDT"
        path = args.cache / f"{base}-{args.start}.json" if args.cache else None
        if path and path.is_file():
            bars = TypeAdapter(list[HistoricalBar]).validate_json(path.read_bytes())
        else:
            bars = await provider.history(await provider.instrument(symbol), "5m", start, end)
            if path:
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text(json.dumps([b.model_dump(mode="json") for b in bars]))
        if not bars or bars[0].open_time != start or bars[-1].available_at != end:
            raise ValueError("Requested dates are incomplete.")
        for minutes, forecast, baseline in replay(bars, symbol, five_only=args.five_only, learning=args.learning,
                                                 direction=args.direction):
            for group in (symbol, f"{minutes}m", "overall"):
                scores[group].append((forecast, baseline))
        print(symbol, "complete", flush=True)
    for group, errors in scores.items():
        print(group, len(errors), "Brier", round(fmean(e[0] for e in errors), 6),
              "original", round(fmean(e[1] for e in errors), 6))


if __name__ == "__main__":
    asyncio.run(main())
