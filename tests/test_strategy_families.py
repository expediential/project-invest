from __future__ import annotations

from datetime import datetime, timedelta, timezone

from project_invest.domain.models import Candle, SignalAction, StrategyFamily, StrategyGenome
from project_invest.services.strategy_signals import StrategySignalEngine


def test_public_rule_variants_require_completed_cross_or_agreeing_horizons():
    engine = StrategySignalEngine()
    def signal(family, prices, held=False):
        genome = StrategyGenome(family=family, short_window=3, long_window=5)
        return engine.generate_signal(genome, make_candles("BTC/USDT", prices), held).action

    cross = StrategyFamily.SMA_CROSS
    assert signal(cross, [10, 10, 9, 9, 9, 16]) == SignalAction.BUY
    assert signal(cross, [10, 9, 9, 9, 16, 16]) == SignalAction.HOLD
    assert signal(cross, [10, 10, 11, 11, 11, 4], True) == SignalAction.SELL
    dual = StrategyFamily.TWO_HORIZON_MOMENTUM
    assert signal(dual, [10, 10, 13, 12, 12, 12]) == SignalAction.HOLD
    assert signal(dual, [10, 10, 13, 12, 12, 12], True) == SignalAction.SELL
    assert signal(dual, [10, 10, 13, 12, 12, 14]) == SignalAction.BUY


def test_rate_of_change_uses_exact_lag_and_holds_on_equal_prices():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.ROC, short_window=3, long_window=5)
    bars = make_candles("BTC/USDT", [100, 120, 120, 120, 120, 101])
    assert engine.generate_signal(genome, bars[:-1]).action == SignalAction.HOLD
    assert engine.generate_signal(genome, bars).action == SignalAction.BUY
    assert "+1.00%" in engine.generate_signal(genome, bars).reason
    assert engine.generate_signal(genome, bars[:-1]+[bars[-1].model_copy(update={"close":100})], True).action == SignalAction.HOLD
    assert engine.generate_signal(genome, bars[:-1]+[bars[-1].model_copy(update={"close":99})], True).action == SignalAction.SELL


def test_cci_uses_mean_absolute_deviation_and_holds_on_flat_prices():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.CCI, short_window=3, long_window=5)
    def series(prices):
        return [bar.model_copy(update={"open":p,"high":p,"low":p,"close":p})
                for bar,p in zip(make_candles("BTC/USDT",prices),prices,strict=True)]
    flat = series([10]*5)
    assert engine.generate_signal(genome, flat, True).action == SignalAction.HOLD
    up = series([10,10,10,10,15])
    assert engine.generate_signal(genome, up[:-1]).action == SignalAction.HOLD
    signal = engine.generate_signal(genome, up)
    assert signal.action == SignalAction.BUY and "+166.67" in signal.reason
    assert engine.generate_signal(genome, series([10,10,10,10,5]), True).action == SignalAction.SELL


def test_aroon_extreme_recency_ties_and_warmup():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.AROON,short_window=3,long_window=5)
    rows = make_candles("ABC",[10,11,12,13,14,15])
    assert engine.generate_signal(genome,rows[:-1]).action == SignalAction.HOLD
    assert engine.generate_signal(genome,rows).action == SignalAction.BUY
    assert engine.generate_signal(genome,make_candles("ABC",[15,14,13,12,11,10]),True).action == SignalAction.SELL
    # The newest bar repeats both extremes. Their ages are both zero.
    rows[-1] = rows[-1].model_copy(update={"low":min(b.low for b in rows)})
    assert engine.generate_signal(genome,rows).action == SignalAction.HOLD


def test_money_flow_weights_by_volume_and_handles_empty_ranges():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.CHAIKIN_MONEY_FLOW,short_window=3,long_window=5)
    rows = [bar.model_copy(update={"open":10,"high":11,"low":9,"close":11,"volume":1})
            for bar in make_candles("ABC",[10]*5)]
    assert engine.generate_signal(genome,rows[:-1]).action == SignalAction.HOLD
    assert engine.generate_signal(genome,rows).action == SignalAction.BUY
    rows[-1] = rows[-1].model_copy(update={"close":9,"volume":20})
    assert engine.generate_signal(genome,rows,True).action == SignalAction.SELL
    rows[-1] = rows[-1].model_copy(update={"low":10,"high":10,"close":10,"volume":100})
    assert engine.generate_signal(genome,rows).action == SignalAction.HOLD
    empty = [bar.model_copy(update={"volume":0}) for bar in rows]
    assert "no reported volume" in engine.generate_signal(genome,empty,True).reason


def make_candles(symbol: str, closes: list[float], volumes: list[float] | None = None) -> list[Candle]:
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    candles: list[Candle] = []
    volume_series = volumes or [10_000.0] * len(closes)

    for index, close in enumerate(closes):
        previous_close = closes[index - 1] if index > 0 else close
        high = max(close, previous_close) * 1.01
        low = min(close, previous_close) * 0.99
        candles.append(
            Candle(
                symbol=symbol,
                timestamp=start + timedelta(days=index),
                open=previous_close,
                high=high,
                low=low,
                close=close,
                volume=volume_series[index],
            )
        )

    return candles


def test_breakout_needs_observed_volume_confirmation():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.BREAKOUT)
    rows = make_candles("ABC", list(range(100, 140)), [0] * 40)
    assert engine.generate_signal(genome, rows).action == SignalAction.HOLD
    rows[-1] = rows[-1].model_copy(update={"volume": 1000})
    assert "volume baseline" in engine.generate_signal(genome, rows).reason
    rows[-2] = rows[-2].model_copy(update={"volume": 100})
    assert engine.generate_signal(genome, rows).action == SignalAction.BUY


def test_trend_following_family_buys_on_clean_uptrend() -> None:
    signal_engine = StrategySignalEngine()
    candles = make_candles("TREND", [100 + (index * 1.5) for index in range(25)])
    genome = StrategyGenome(
        family=StrategyFamily.TREND_FOLLOWING,
        short_window=5,
        long_window=12,
        momentum_threshold=0.0,
    )

    signal = signal_engine.generate_signal(genome, candles, has_position=False)

    assert signal.action == SignalAction.BUY


def test_mean_reversion_family_buys_after_deep_pullback() -> None:
    signal_engine = StrategySignalEngine()
    closes = [
        100,
        101,
        102,
        103,
        104,
        105,
        106,
        107,
        108,
        109,
        110,
        111,
        112,
        113,
        114,
        115,
        115,
        115,
        114,
        113,
        111,
        109,
        108,
        107,
    ]
    candles = make_candles("MEAN", closes)
    genome = StrategyGenome(
        family=StrategyFamily.MEAN_REVERSION,
        short_window=5,
        long_window=20,
        mean_reversion_threshold=0.01,
        rsi_entry_threshold=45.0,
        rsi_exit_threshold=58.0,
    )

    signal = signal_engine.generate_signal(genome, candles, has_position=False)

    assert signal.action == SignalAction.BUY


def test_pullback_cannot_be_its_own_recovery_exit():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.MEAN_REVERSION, short_window=5, long_window=20,
                            mean_reversion_threshold=.01, rsi_entry_threshold=40, rsi_exit_threshold=55)
    bars = make_candles("MEAN", [100.] * 21 + [99.5])
    assert engine.generate_signal(genome, bars).action == SignalAction.BUY
    assert engine.generate_signal(genome, bars, has_position=True).action == SignalAction.HOLD
    recovered = make_candles("MEAN", [100.] * 21 + [99.5, 100.1])
    assert engine.generate_signal(genome, recovered, has_position=True).action == SignalAction.SELL


def test_breakout_family_buys_on_volume_confirmed_breakout() -> None:
    signal_engine = StrategySignalEngine()
    closes = [
        100.0,
        100.3,
        99.9,
        100.2,
        100.1,
        100.0,
        100.4,
        100.2,
        99.8,
        100.1,
        100.0,
        100.3,
        100.1,
        100.2,
        100.4,
        100.1,
        100.3,
        100.2,
        100.4,
        100.3,
        103.5,
    ]
    volumes = [10_000.0] * 20 + [24_000.0]
    candles = make_candles("BRK", closes, volumes=volumes)
    genome = StrategyGenome(
        family=StrategyFamily.BREAKOUT,
        short_window=5,
        long_window=12,
        momentum_threshold=0.0,
        breakout_lookback=15,
        breakout_buffer=0.001,
        volume_confirmation=1.2,
    )

    signal = signal_engine.generate_signal(genome, candles, has_position=False)

    assert signal.action == SignalAction.BUY
