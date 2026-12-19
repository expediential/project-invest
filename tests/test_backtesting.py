from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from project_invest.domain.models import Candle, StrategyFamily, StrategyGenome
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.services.strategy_catalog import catalog_genomes


def make_trending_candles(count: int) -> list[Candle]:
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    candles: list[Candle] = []
    price = 100.0
    for index in range(count):
        close = price * 1.01
        candles.append(
            Candle(
                symbol="TREND",
                timestamp=start + timedelta(days=index),
                open=price,
                high=close * 1.01,
                low=price * 0.995,
                close=close,
                volume=10_000 + index,
            )
        )
        price = close
    return candles


@pytest.mark.parametrize(("opening", "high", "low", "expected"), [
    (90, 92, 87, 90),       # Entire candle below the stop.
    (115, 118, 89, 115),    # Target reached at the open, before the low.
    (100, 115, 90, 95),     # Unknown intrabar ordering retains stop priority.
    (100, 108, 98, None),
])
def test_protective_exit_respects_opening_price(opening, high, low, expected):
    engine = BacktestingEngine(StrategySignalEngine(), 0, 0, .05)
    genome = StrategyGenome(stop_loss_pct=.05, take_profit_pct=.10)
    candle = make_trending_candles(1)[0].model_copy(
        update={"open": opening, "high": high, "low": low, "close": opening})
    assert engine._determine_exit_price(candle, {"entry_price": 100}, genome) == expected


@pytest.mark.parametrize("close,expected", [(100, None), (92, 92), (114, 114)])
def test_crypto_protective_exit_uses_observable_close(close, expected):
    engine = BacktestingEngine(StrategySignalEngine(), 0, 0, .05, close_only_exits=True)
    genome = StrategyGenome(stop_loss_pct=.05, take_profit_pct=.10)
    bar = make_trending_candles(1)[0].model_copy(
        update={"open": 100, "high": 115, "low": 90, "close": close})
    assert engine._determine_exit_price(bar, {"entry_price": 100}, genome) == expected


def test_hourly_filter_waits_for_complete_hours_and_recovers_after_gap():
    from project_invest.services.multi_timeframe import MultiTimeframeGate
    gate = MultiTimeframeGate(["1h"], short_window=3, long_window=5)
    rows = make_trending_candles(48)
    start = rows[0].timestamp
    for i, row in enumerate(rows):
        row.timestamp = start + timedelta(minutes=15*i)
    mask = gate.hourly_entries(rows)
    assert mask == [False]*19 + [True]*29
    rows[23].close = 50
    assert gate.hourly_entries(rows)[:24] == mask[:23] + [False]
    assert gate.hourly_entries(rows[:24]+rows[25:])[24:] == [False]*22 + [True]
    engine = BacktestingEngine(StrategySignalEngine(), 0, 0, .05, hourly_gate=gate)
    result = engine.run("TREND", rows, StrategyGenome(family=StrategyFamily.ROC, long_window=10), 10000)
    assert result.trades[0].entry_time == rows[19].timestamp
    assert result.trades[0].exit_time == rows[23].timestamp


def test_intraday_backtest_sizes_at_quote_under_paper_position_cap():
    from project_invest.domain.models import RiskLimits
    from project_invest.domain.quantity import floor_quantity
    from project_invest.services.risk import RiskManager
    manager = RiskManager(RiskLimits(max_risk_per_trade=.01, max_daily_loss=.03, max_positions=4,
                          max_gross_exposure=.8, max_position_pct=.08, max_drawdown=.2), quantity_step=.000001)
    engine = BacktestingEngine(StrategySignalEngine(), 8, 3, .01, quantity_step=.000001, risk_manager=manager)
    genome = StrategyGenome(family=StrategyFamily.ROC, long_window=10, risk_fraction=.25)
    bars = make_trending_candles(40)
    trade = engine.run("TREND", bars, genome, 10000).trades[0]
    assert trade.quantity == floor_quantity(800 / bars[10].close, .000001)
    assert trade.entry_price > bars[10].close
    assert manager.entry_quantity(10000, 10000, 0, 100, genome.model_copy(update={"risk_fraction":.01}), .1) == .5


def test_backtester_finds_positive_result_on_clean_trend() -> None:
    signal_engine = StrategySignalEngine()
    backtester = BacktestingEngine(
        signal_engine=signal_engine,
        slippage_bps=0,
        fee_bps=0,
        max_risk_per_trade=0.05,
    )
    genome = StrategyGenome(
        family=StrategyFamily.TREND_FOLLOWING,
        short_window=3,
        long_window=8,
        momentum_threshold=0.0,
        stop_loss_pct=0.02,
        take_profit_pct=0.2,
        risk_fraction=0.25,
    )

    result = backtester.run("TREND", make_trending_candles(40), genome, initial_capital=100000.0)

    assert result.metrics.trades >= 1
    assert result.metrics.final_equity >= 100000.0
    assert result.metrics.total_return >= 0


def test_final_close_cannot_generate_fee_only_trade():
    rows = make_trending_candles(80)
    genome = StrategyGenome(family=StrategyFamily.TREND_FOLLOWING, short_window=3,
                            long_window=8, momentum_threshold=0, take_profit_pct=.2)
    engine = BacktestingEngine(StrategySignalEngine(), 5, 8, .05)
    last_only = engine.run("TREND", rows, genome, 100000, trade_start_index=len(rows)-1)
    assert not last_only.trades and last_only.metrics.final_equity == 100000
    result = engine.run("TREND", rows, genome, 100000, trade_start_index=len(rows)-2)
    assert len(result.trades) == 1
    assert result.trades[0].entry_time == rows[-2].timestamp
    assert result.trades[0].exit_time == rows[-1].timestamp
    assert result.trades[0].cutoff_exit
    assert result.metrics.rule_exits.trades == 0
    assert result.metrics.rule_exits.pnl == 0
    assert result.metrics.total_return > 0


def test_training_excludes_the_entire_unfinished_exposure_but_keeps_prior_gains():
    bars = make_trending_candles(28)
    engine = BacktestingEngine(StrategySignalEngine(), 8, 3, .05, close_only_exits=True)
    g = StrategyGenome(family=StrategyFamily.ROC, short_window=3, long_window=8, take_profit_pct=.11)
    run = engine.run("TREND", bars, g, 10000)
    assert [t.cutoff_exit for t in run.trades] == [False, True]
    full, settled = engine.training_metrics("TREND", bars, g, 10000)
    assert full == run.metrics and settled.trades == 1
    assert full.total_return > settled.total_return > 0
    assert settled.final_equity == round(10000 + run.trades[0].pnl, 4)
    bars[-1].close *= .97
    changed, flat = engine.training_metrics("TREND", bars, g, 10000)
    assert changed != full and flat == settled


def test_last_bar_target_is_not_a_forced_exit():
    rows = make_trending_candles(80)
    rows[-1].close = rows[-2].close * 1.08
    genome = StrategyGenome(family=StrategyFamily.ROC, short_window=3, long_window=8, take_profit_pct=.05)
    engine = BacktestingEngine(StrategySignalEngine(), 8, 3, .05, close_only_exits=True)
    result = engine.run("TREND", rows, genome, 10000, trade_start_index=78)
    assert not result.trades[0].cutoff_exit
    assert result.metrics.rule_exits.trades == 1
    assert result.metrics.rule_exits.pnl == pytest.approx(result.metrics.final_equity - 10000)


def test_every_walk_forward_boundary_is_excluded_from_rule_exit_profits():
    rows = make_trending_candles(360)
    for i, bar in enumerate(rows):
        bar.close = 100 + i * .01
    genome = StrategyGenome(family=StrategyFamily.ROC, short_window=3, long_window=8, take_profit_pct=.15)
    engine = BacktestingEngine(StrategySignalEngine(), 0, 0, .05, close_only_exits=True)
    result = engine.run_walk_forward("TREND", rows, genome, 10000)
    assert result.trades == 3 and result.total_return > 0
    assert result.rule_exits.trades == 0 and result.rule_exits.pnl == 0


def test_walk_forward_equity_samples_cover_only_evaluated_bars(monkeypatch):
    rows = make_trending_candles(80)
    genome = StrategyGenome(family=StrategyFamily.TREND_FOLLOWING, short_window=3,
                            long_window=8, momentum_threshold=0, take_profit_pct=.2)
    engine = BacktestingEngine(StrategySignalEngine(), 5, 8, .05)
    samples = []
    def capture(curve):
        samples.extend(curve)
        return 0
    monkeypatch.setattr(engine, "_sharpe_ratio", capture)
    result = engine.run("TREND", rows, genome, 100000, trade_start_index=77)
    assert len(samples) == 4  # Initial capital and one closing valuation per evaluated bar.
    assert samples[-1] == result.metrics.final_equity


def test_prepared_backtest_matches_per_bar_signal_evaluation():
    ordinary = StrategySignalEngine()

    class PerBarEngine(StrategySignalEngine):
        calls = 0

        def generate_signal(self, genome, candles, has_position=False):
            self.calls += 1
            return ordinary.generate_signal(genome, candles, has_position)

    rows = make_trending_candles(160)
    reference = BacktestingEngine(PerBarEngine(), 8, 3, .05)
    optimized = BacktestingEngine(ordinary, 8, 3, .05)
    for genome in catalog_genomes(1):  # Includes volume confirmation and each family.
        assert optimized.run("TREND", rows, genome, 10000) == reference.run("TREND", rows, genome, 10000)
    assert reference.signal_engine.calls > len(rows)


def test_validation_measures_one_cash_account_across_fold_boundaries(monkeypatch):
    from statistics import fmean, stdev
    from project_invest.domain.models import BacktestTrade

    engine = BacktestingEngine(StrategySignalEngine(), 0, 0, .05, periods_per_year=1)
    monkeypatch.setattr(engine, "_walk_forward_bounds", lambda *_: (1, 10, 3, 23))
    starting_cash = []
    def simulate(symbol, bars, genome, cash, equity_curve, trades, trade_start_index):
        starting_cash.append(cash)
        pnls = (20, -10) if len(starting_cash) == 1 else (-11, 1)
        for bar, pnl in zip(bars[trade_start_index:], pnls):
            cash += pnl
            equity_curve.append(cash)
            trades.append(BacktestTrade(symbol=symbol, strategy_id=genome.strategy_id, entry_time=bar.timestamp,
                                        exit_time=bar.timestamp, entry_price=100, exit_price=100+pnl,
                                        quantity=1, pnl=pnl, return_pct=pnl/100))
        return cash
    monkeypatch.setattr(engine, "_simulate", simulate)
    metrics = engine.run_walk_forward("TREND", make_trending_candles(100), StrategyGenome(), 100)
    returns = [.2, 110/120-1, 99/110-1, 100/99-1]
    assert starting_cash == [100, 110]
    assert metrics.final_equity == 100 and metrics.trades == 4
    assert metrics.win_rate == .5 and metrics.profit_factor == 1
    assert metrics.max_drawdown == pytest.approx(1-99/120)
    assert metrics.sharpe_ratio == pytest.approx(fmean(returns)/stdev(returns), abs=1e-6)


def test_walk_forward_validation_preserves_positive_trend_edge() -> None:
    signal_engine = StrategySignalEngine()
    backtester = BacktestingEngine(
        signal_engine=signal_engine,
        slippage_bps=0,
        fee_bps=0,
        max_risk_per_trade=0.05,
    )
    genome = StrategyGenome(
        family=StrategyFamily.TREND_FOLLOWING,
        short_window=5,
        long_window=18,
        momentum_threshold=0.0,
        stop_loss_pct=0.02,
        take_profit_pct=0.18,
        risk_fraction=0.2,
    )

    metrics = backtester.run_walk_forward("TREND", make_trending_candles(180), genome, initial_capital=100000.0)

    assert metrics.trades >= 1
    assert metrics.final_equity >= 100000.0
    assert metrics.total_return >= 0


def test_short_history_cannot_report_in_sample_trades_as_validation() -> None:
    engine = BacktestingEngine(StrategySignalEngine(), 0, 0, .05)
    genome = StrategyGenome(family=StrategyFamily.TREND_FOLLOWING, long_window=20,
                            short_window=10, momentum_threshold=0)
    bars = make_trending_candles(80)
    assert engine.run("TREND", bars, genome, 100000).metrics.trades > 0
    validation = engine.run_walk_forward("TREND", bars, genome, 100000)
    assert validation.trades == 0 and validation.total_return == 0


def test_walk_forward_excludes_the_final_holdout_from_candidate_validation() -> None:
    signal_engine = StrategySignalEngine()
    backtester = BacktestingEngine(
        signal_engine=signal_engine,
        slippage_bps=0,
        fee_bps=0,
        max_risk_per_trade=0.05,
    )
    genome = StrategyGenome(
        family=StrategyFamily.TREND_FOLLOWING,
        short_window=5,
        long_window=18,
        momentum_threshold=0.0,
    )
    candles = make_trending_candles(180)
    altered_holdout = [candle.model_copy() for candle in candles]
    for index in range(144, len(altered_holdout)):
        candle = altered_holdout[index]
        altered_holdout[index] = candle.model_copy(update={"close": candle.close * 0.1, "low": candle.low * 0.1})

    original = backtester.run_walk_forward("TREND", candles, genome, initial_capital=100000.0)
    perturbed = backtester.run_walk_forward("TREND", altered_holdout, genome, initial_capital=100000.0)

    assert original == perturbed
