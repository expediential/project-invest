from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta, timezone
from statistics import fmean

from project_invest.domain.instruments import RESOLUTIONS
from project_invest.domain.models import Candle, SignalAction, TradeSignal
from project_invest.providers.base import MarketDataIntegrityError


def check_spot_confirmation(base: Candle, base_interval: str, latest: Candle, interval: str) -> None:
    """Use only the witnessed interval that was current at the signal close."""
    if base.data_source != "binance_public_spot":
        return
    decision_at = base.timestamp + timedelta(seconds=RESOLUTIONS[base_interval])
    step = timedelta(seconds=RESOLUTIONS[interval])
    closed_at = latest.timestamp + step
    if (latest.symbol != base.symbol or latest.data_source != base.data_source
            or not closed_at <= decision_at < closed_at + step):
        raise MarketDataIntegrityError(f"{interval} confirmation does not match the decision close")


@dataclass(frozen=True)
class TimeframeAlignment:
    interval: str
    direction: str
    strength: float


class MultiTimeframeGate:
    def __init__(
        self,
        intervals: list[str],
        short_window: int = 10,
        long_window: int = 30,
        min_trend_strength: float = 0.0015,
    ) -> None:
        self.intervals = list(dict.fromkeys(interval for interval in intervals if interval))
        self.short_window = max(3, short_window)
        self.long_window = max(self.short_window + 2, long_window)
        self.min_trend_strength = max(0.0, min_trend_strength)

    def hourly_entries(self, candles: list[Candle]) -> list[bool]:
        """Reconstruct the completed-hour close filter on 15-minute open timestamps."""
        if self.intervals != ["1h"]:
            raise ValueError("Hourly reconstruction requires a single 1h gate")
        step = timedelta(minutes=15)
        closes = []
        allowed = False
        mask = []
        previous = None
        count = 0
        for bar in candles:
            stamp = bar.timestamp
            if stamp.utcoffset() is None or stamp.minute % 15 or stamp.second or stamp.microsecond:
                raise ValueError("Expected timezone-aware 15-minute candles")
            stamp = stamp.astimezone(timezone.utc)
            if previous is None or stamp != previous + step:
                closes.clear()
                count = 0
                allowed = False
            count += 1
            previous = stamp
            if stamp.minute == 45 and count >= 4:
                closes.append(bar)
                if len(closes) >= self.long_window:
                    allowed = self._trend_direction(closes)[0] != "down"
            mask.append(allowed)
        return mask

    def apply(
        self,
        signal: TradeSignal,
        candles_by_interval: dict[str, list[Candle]],
    ) -> tuple[TradeSignal, list[TimeframeAlignment]]:
        alignments: list[TimeframeAlignment] = []

        for interval in self.intervals:
            candles = candles_by_interval.get(interval, [])
            direction, strength = self._trend_direction(candles)
            alignments.append(
                TimeframeAlignment(
                    interval=interval,
                    direction=direction,
                    strength=round(strength, 6),
                )
            )

        if signal.action == SignalAction.BUY:
            down_alignments = [alignment for alignment in alignments if alignment.direction == "down"]
            up_alignments = [alignment for alignment in alignments if alignment.direction == "up"]
            strong_down_alignments = [
                alignment
                for alignment in down_alignments
                if abs(alignment.strength) >= max(self.min_trend_strength * 2.5, 0.003)
            ]
            majority_down = len(down_alignments) > (len(alignments) / 2)
            should_block = (
                (len(alignments) <= 1 and down_alignments)
                or majority_down
                or (bool(strong_down_alignments) and not up_alignments)
            )
            if should_block:
                blockers = [alignment.interval for alignment in (strong_down_alignments or down_alignments)]
                reason = f"Multi-timeframe gate blocked buy: downtrend on {', '.join(blockers)}."
                return (
                    signal.model_copy(
                        update={
                            "action": SignalAction.HOLD,
                            "confidence": 0.0,
                            "reason": reason,
                        }
                    ),
                    alignments,
                )
            if down_alignments:
                blockers = ", ".join(alignment.interval for alignment in down_alignments)
                return (
                    signal.model_copy(
                        update={
                            "confidence": round(signal.confidence * 0.55, 4),
                            "reason": f"Multi-timeframe check is mixed; buy allowed with reduced confidence despite weakness on {blockers}.",
                        }
                    ),
                    alignments,
                )

        return signal, alignments

    def _trend_direction(self, candles: list[Candle]) -> tuple[str, float]:
        if len(candles) < self.long_window:
            return "flat", 0.0

        closes = [candle.close for candle in candles[-self.long_window:]]
        short_ma = fmean(closes[-self.short_window :])
        long_ma = fmean(closes[-self.long_window :])
        if long_ma == 0:
            return "flat", 0.0
        strength = (short_ma - long_ma) / long_ma
        if strength > self.min_trend_strength:
            return "up", strength
        if strength < -self.min_trend_strength:
            return "down", strength
        return "flat", strength
