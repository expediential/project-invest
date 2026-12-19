from __future__ import annotations

from statistics import fmean

from project_invest.domain.models import Candle, EntryFilter, SignalAction, StrategyGenome, TradeSignal
from project_invest.services.strategy_library import StrategyLibrary


class StrategySignalEngine:
    def __init__(self) -> None:
        self.library = StrategyLibrary()

    def generate_signal(
        self,
        genome: StrategyGenome,
        candles: list[Candle],
        has_position: bool = False,
    ) -> TradeSignal:
        genome = self.normalize_genome(genome)
        if len(candles) < self.library.required_bars(genome):
            return TradeSignal(
                symbol=candles[-1].symbol if candles else "UNKNOWN",
                action=SignalAction.HOLD,
                confidence=0.0,
                reason="Insufficient history for the selected strategy family.",
                strategy_id=genome.strategy_id,
            )
        return self.signal_for_window(genome, candles, has_position)

    def signal_for_window(self, genome: StrategyGenome, candles: list[Candle], has_position: bool) -> TradeSignal:
        """Evaluate a normalized genome on a window with sufficient family history."""
        signal = self.library.generate_signal(genome, candles, has_position)
        if signal.action != SignalAction.BUY or genome.entry_filter == EntryFilter.NONE:
            return signal
        if self._entry_confirmed(genome.entry_filter, candles):
            return signal
        return signal.model_copy(update={"action":SignalAction.HOLD, "confidence":0.0,
            "reason":f"Entry confirmation pending: {genome.entry_filter.value.replace('_', ' ')}. {signal.reason}"})

    @staticmethod
    def _entry_confirmed(rule: EntryFilter, candles: list[Candle]) -> bool:
        last = candles[-1]
        if rule == EntryFilter.UPPER_CLOSE:
            return last.close > (last.high + last.low) / 2
        if rule == EntryFilter.POSITIVE_CLOSE:
            return len(candles) >= 2 and last.close > candles[-2].close
        if rule == EntryFilter.AFTER_DECLINE:
            return len(candles) >= 289 and last.close < .96 * candles[-289].close
        if rule == EntryFilter.RANGE_BOUND:
            if len(candles) < 97:
                return False
            reference = candles[-97].close
            return .98 * reference <= last.close <= 1.02 * reference
        if len(candles) < 21:
            return False
        prior = candles[-21:-1]
        if rule == EntryFilter.ABOVE_VOLUME:
            return last.volume > fmean(bar.volume for bar in prior)
        span = last.high - last.low
        prior_span = fmean(bar.high - bar.low for bar in prior)
        if rule == EntryFilter.EXPANDING_RANGE:
            return span > prior_span
        return 0 < span < prior_span

    def required_bars(self, genome: StrategyGenome) -> int:
        genome = self.normalize_genome(genome)
        bars = self.library.required_bars(genome)
        if genome.entry_filter == EntryFilter.AFTER_DECLINE:
            return max(289, bars)
        if genome.entry_filter == EntryFilter.RANGE_BOUND:
            return max(97, bars)
        if genome.entry_filter in (EntryFilter.ABOVE_VOLUME, EntryFilter.EXPANDING_RANGE, EntryFilter.CONTRACTING_RANGE):
            return max(21, bars)
        return bars

    def normalize_genome(self, genome: StrategyGenome) -> StrategyGenome:
        short_window = max(3, min(genome.short_window, 42))
        long_window = max(short_window + 2, min(genome.long_window, 96))
        rsi_entry_threshold = max(15.0, min(genome.rsi_entry_threshold, 65.0))
        rsi_exit_threshold = max(rsi_entry_threshold + 4.0, min(genome.rsi_exit_threshold, 85.0))
        return genome.model_copy(
            update={
                "short_window": short_window,
                "long_window": long_window,
                "momentum_threshold": max(0.0, min(genome.momentum_threshold, 0.045)),
                "mean_reversion_threshold": max(0.0005, min(genome.mean_reversion_threshold, 0.04)),
                "rsi_entry_threshold": rsi_entry_threshold,
                "rsi_exit_threshold": rsi_exit_threshold,
                "breakout_lookback": max(6, min(genome.breakout_lookback, 72)),
                "breakout_buffer": max(0.0, min(genome.breakout_buffer, 0.02)),
                "volume_confirmation": max(0.55, min(genome.volume_confirmation, 2.1)),
                "stop_loss_pct": max(0.005, min(genome.stop_loss_pct, 0.15)),
                "take_profit_pct": max(0.01, min(genome.take_profit_pct, 0.25)),
                "risk_fraction": max(0.01, min(genome.risk_fraction, 0.35)),
            }
        )
