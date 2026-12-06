"""Reconstruct a closed Binance decision candle from frozen, same-pair observations."""
from datetime import timedelta
import hashlib
import json
import math

from pydantic import BaseModel, Field

from project_invest.domain.instruments import HistoricalBar, RESOLUTIONS


class CandleWitness(BaseModel):
    child_interval: str
    observations: list[HistoricalBar]
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


CHILD_INTERVALS = {"15m": "5m", "1h": "15m"}


def reconcile_binance_candle(symbol, interval, parent, children):
    child_interval = CHILD_INTERVALS[interval]
    step = timedelta(seconds=RESOLUTIONS[child_interval])
    expected = RESOLUTIONS[interval] // RESOLUTIONS[child_interval]
    if (len(children) != expected or parent.available_at != parent.open_time + expected * step or any(
        bar.open_time != parent.open_time + i * step or bar.available_at != bar.open_time + step
        for i, bar in enumerate(children)
    )):
        raise ValueError(f"{symbol} {interval}: incomplete {child_interval} cross-check")
    prices = (children[0].open, max(b.high for b in children), min(b.low for b in children), children[-1].close)
    # HistoricalBar holds binary64 values. Allow two representable steps in the summed volume.
    volume = math.fsum(b.volume for b in children)
    if prices != (parent.open, parent.high, parent.low, parent.close) or abs(volume-parent.volume) > 2 * math.ulp(parent.volume):
        raise ValueError(f"{symbol} {interval}: OHLCV disagrees with {child_interval} observations")
    record = [f"BINANCE:SPOT:{symbol}", interval, parent.model_dump(mode="json"), child_interval,
              [b.model_dump(mode="json") for b in children]]
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return CandleWitness(child_interval=child_interval, observations=children, digest=hashlib.sha256(encoded).hexdigest())
