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
