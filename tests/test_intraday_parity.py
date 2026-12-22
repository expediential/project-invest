from datetime import datetime, timedelta, timezone

import pytest

from project_invest.domain.models import Candle, RiskLimits, SignalAction, StrategyGenome, TradeSignal
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.paper_trading import PaperBroker
from project_invest.services.risk import RiskManager
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.storage.data_lake import LocalDataLake


class AlwaysEnter(StrategySignalEngine):
    def required_bars(self, genome):
        return 1

    def generate_signal(self, genome, candles, has_position=False):
        return TradeSignal(symbol="SOL/USDT", action="HOLD" if has_position else "BUY",
                           confidence=1., strategy_id=genome.strategy_id, reason="fixture")


def market(prices):
    start = datetime(2025, 1, 1, 19, 15, tzinfo=timezone.utc)
    return [Candle(symbol="SOL/USDT", timestamp=start + timedelta(minutes=i*15),
                   open=p, close=p, high=p, low=p, volume=100, data_source="mock")
            for i, p in enumerate(prices)]


def simulation(daily=.1, drawdown=.2):
    limits = RiskLimits(max_daily_loss=daily, max_drawdown=drawdown, max_risk_per_trade=.02,
                        max_gross_exposure=.8, max_position_pct=.08, max_positions=4)
    return BacktestingEngine(AlwaysEnter(), 8, 3, .02, quantity_step=.000001,
                             close_only_exits=True, risk_manager=RiskManager(limits, .000001))


@pytest.mark.parametrize("last,forced", [(59.6137, True), (66.0827, False)])
def test_fractional_ledger_matches_paper_on_both_exit_paths(tmp_path, last, forced):
    engine = simulation()
    storage = LocalDataLake(tmp_path)
    broker = PaperBroker(storage, engine.risk_manager, 10000, 8, 3)
    g = StrategyGenome()
    bars = market([60.29123, last])
    buy = engine.signal_engine.generate_signal(g, bars[:1])
    paid = broker.execute_signal(buy, bars[0].close, g)
    sold = broker.execute_signal(buy.model_copy(update={"action": SignalAction.SELL}), last, g)
    result = engine.run(buy.symbol, bars, g, 10000)
    [trade] = result.trades
    assert trade.cutoff_exit is forced
    assert trade.quantity == paid.quantity and trade.exit_price == sold.fill_price
    assert trade.pnl == sold.realized_pnl
    assert result.metrics.final_equity == storage.load_portfolio().cash
    stats = result.metrics.rule_exits
    if forced:
        assert stats.margin_bps is None and stats.entry_notional == 0
    else:
        assert stats.before_costs == pytest.approx((last - bars[0].close) * trade.quantity)
        assert stats.entry_notional == pytest.approx(bars[0].close * trade.quantity)
        assert stats.cost_drag == round(stats.before_costs - trade.pnl, 4)
        assert stats.margin_bps == pytest.approx(10000 * trade.pnl / stats.entry_notional)


def test_cost_resilience_only_uses_supported_training_exits():
    from project_invest.domain.models import BacktestMetrics, RuleExitStats, StrategyEvaluation
    from project_invest.services.strategy_evolution import StrategyEvolutionEngine
    from types import SimpleNamespace

    bt = simulation()
    gate = SimpleNamespace(thresholds=SimpleNamespace(min_validation_trades=20))
    engine = StrategyEvolutionEngine(bt, bt.signal_engine, 20, 3, 42, 10000, promotion_gate=gate,
                                     crypto_intraday=True)
    def trial(score, gross, count=30, largest=20):
        exits = RuleExitStats(trades=count, wins=10, gross_profit=100, largest_win=largest, gross_loss=80,
                              initial_capital=10000, entry_notional=5000, before_costs=gross)
        metrics = BacktestMetrics(trades=count, win_rate=.33, total_return=.002, profit_factor=1.25,
                                  final_equity=10020, max_drawdown=.01, sharpe_ratio=1, rule_exits=exits)
        return StrategyEvaluation(genome=StrategyGenome(), score=score, metrics=metrics)

    resilient, thin, legacy, small = trial(1, 31), trial(2, 43), trial(3, None), trial(4, 21, 19)
    for other in (thin, legacy, small):
        assert engine._breeding_rank(resilient) > engine._breeding_rank(other)
    assert thin.score == 2 and thin.metrics.rule_exits.pnl == 20
    assert legacy.metrics.rule_exits.cost_drag is None

    # The two stresses are independent. A result dominated by one winner
    # must not outrank a supported rule which survives both checks.
    balanced = trial(.4, 31, largest=15)
    for weaker in (resilient, trial(5, 31, largest=35), trial(6, 40, largest=15),
                   trial(7, 19, largest=15), trial(8, 31, count=20, largest=15)):
        assert engine._breeding_rank(balanced) > engine._breeding_rank(weaker)
    same_tier = trial(.5, 31, largest=15)
    assert engine._breeding_rank(same_tier) > engine._breeding_rank(balanced)
    before = engine._breeding_rank(balanced)
    balanced.holdout_metrics = thin.metrics
    balanced.validation_metrics = small.metrics
    assert engine._breeding_rank(balanced) == before


def test_daily_loss_survives_fold_and_resets_only_at_utc_close(monkeypatch):
    engine = simulation(daily=.003)
    bars = market([100.] * 6 + [90.] * 19)
    g = StrategyGenome(risk_fraction=.1, stop_loss_pct=.02)
    run = engine.run("SOL/USDT", bars, g, 10000, trade_start_index=5)
    assert [t.entry_time for t in run.trades] == [bars[5].timestamp, bars[18].timestamp]
    assert bars[18].timestamp.hour == 23 and bars[18].timestamp.minute == 45
    monkeypatch.setattr(engine, "_walk_forward_bounds", lambda *_: (1, 10, 5, 25))
    assert engine.run_walk_forward("SOL/USDT", bars, g, 10000) == run.metrics
    blocked = simulation(drawdown=.003).run("SOL/USDT", bars, g, 10000, trade_start_index=5)
    assert len(blocked.trades) == 1 and not blocked.trades[0].cutoff_exit


def test_intraday_offspring_try_distinct_entries_before_repeating_a_flow_signal():
    from project_invest.domain.models import StrategyFamily
    from project_invest.services.strategy_catalog import FILTERS
    from project_invest.services.strategy_evolution import StrategyEvolutionEngine, trading_rule
    bt = simulation()
    engine = StrategyEvolutionEngine(bt, bt.signal_engine, 20, 3, 42, 10000, crypto_intraday=True)
    g = StrategyGenome(family=StrategyFamily.CHAIKIN_MONEY_FLOW, long_window=68)
    tried = {trading_rule(g)}
    filters = {g.entry_filter}
    for i in range(len(FILTERS)-1):
        child = g.model_copy(update={"stop_loss_pct": .01 + i*.001})
        result = engine._distinct(child, tried)
        assert result.entry_filter not in filters and result.stop_loss_pct == child.stop_loss_pct
        filters.add(result.entry_filter)
    assert filters == set(FILTERS)
    other = g.model_copy(update={"long_window":69})
    assert engine._distinct(other, tried) == other
    engine.crypto_intraday = False
    control = g.model_copy(update={"stop_loss_pct": .05})
    assert engine._distinct(control, {trading_rule(g)}) == control
