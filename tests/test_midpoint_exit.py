from datetime import datetime, timedelta, timezone

from project_invest.domain.models import Candle, SignalAction
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.strategy_catalog import intraday_regime_trials
from project_invest.services.strategy_signals import StrategySignalEngine


def _pair():
    rules = {g.strategy_id: g for g in intraday_regime_trials()}
    name = "spot-donchian-16-96-after_decline"
    return rules[name], rules[name + "-midpoint"]


def _bars():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    closes = [110] + [100] * 287 + [100.5, 100, 100]
    return [
        Candle(symbol="SOL/USDT", timestamp=start + timedelta(minutes=15 * i),
               open=price, high=price + .25, low=price - .25, close=price, volume=50)
        for i, price in enumerate(closes)
    ]


def test_midpoint_trial_preserves_decline_entry_and_uses_prior_short_channel_only():
    control, trial = _pair()
    assert not control.midpoint_exit and trial.midpoint_exit
    assert trial.model_copy(update={"strategy_id": control.strategy_id, "midpoint_exit": False}) == control
    rows = _bars()
    engine = StrategySignalEngine()
    for rule in (control, trial):
        assert engine.generate_signal(rule, rows[:289]).action == SignalAction.BUY
        assert engine.generate_signal(rule, rows[1:289]).action == SignalAction.HOLD

    # The breakout leaves a prior 16-bar channel of 99.75–100.75.
    window = rows[:290]
    window[-18].low = 90  # Older than the exit channel but inside the entry channel.
    decision = window[-1]
    decision.low = 70
    assert engine.generate_signal(control, window, has_position=True).action == SignalAction.HOLD
    exit_signal = engine.generate_signal(trial, window, has_position=True)
    assert exit_signal.action == SignalAction.SELL
    assert "exit midpoint 100.2500" in exit_signal.reason
    decision.close = 100.25
    decision.high = 180
    assert engine.generate_signal(trial, window, has_position=True).action == SignalAction.HOLD


def test_midpoint_exit_closes_before_simulation_cutoff_at_the_completed_close():
    control, trial = _pair()
    rows = _bars()
    backtester = BacktestingEngine(StrategySignalEngine(), slippage_bps=8, fee_bps=3,
                                  max_risk_per_trade=.01, quantity_step=.000001, close_only_exits=True)
    [original] = backtester.run("SOL/USDT", rows, control, 10000).trades
    [updated] = backtester.run("SOL/USDT", rows, trial, 10000).trades
    assert original.entry_time == updated.entry_time == rows[-3].timestamp
    assert original.exit_time == rows[-1].timestamp
    assert original.cutoff_exit and not updated.cutoff_exit
    assert updated.exit_time == rows[-2].timestamp
    assert updated.exit_price == 99.92
    assert updated.pnl < 0
