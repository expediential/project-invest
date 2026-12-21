import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from project_invest.domain.models import (
    ExecutionOrder, RiskLimits, SignalAction, StrategyGenome, TradeMemoryRecord, TradeSignal,
)
from project_invest.rie.outcomes import verified_outcomes
from project_invest.services.paper_trading import PaperBroker
from project_invest.services.risk import RiskManager
from project_invest.services.trade_memory import TradeMemoryService
from project_invest.storage.data_lake import LocalDataLake


SYMBOL = "SOL/USDT"
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def round_trip(key="1", end=NOW):
    entry = end - timedelta(minutes=30)
    common = dict(mode="paper", symbol=SYMBOL, strategy_id="rule", strategy_family="donchian",
                  quantity=2, status="FILLED", note="untrusted detail")
    buy = ExecutionOrder(**common, trade_id="entry-"+key, action="BUY", timestamp=entry,
                         requested_price=99, fill_price=100, fee_paid=1)
    sell = ExecutionOrder(**common, trade_id="exit-"+key, action="SELL", timestamp=end,
                          requested_price=111, fill_price=110, fee_paid=2, realized_pnl=17)
    record = TradeMemoryRecord(symbol=SYMBOL, strategy_id="rule", strategy_family="donchian",
        entry_trade_id=buy.trade_id, exit_trade_id=sell.trade_id, opened_at=entry, closed_at=end,
        quantity=2, entry_price=100, exit_price=110, entry_fee=1, exit_fee=2, status="closed",
        outcome="win", success_label=1, realized_pnl=17, return_pct=8.4577, entry_note="private note")
    return [buy, sell], record


def checked(orders, records):
    storage = SimpleNamespace(load_trades=lambda: orders, load_trade_memory=lambda: records)
    return verified_outcomes(storage, SYMBOL, NOW)


def test_verified_round_trips_are_symbol_scoped_sorted_and_minimal():
    older, first = round_trip("first", NOW - timedelta(hours=1))
    later, second = round_trip("second")
    other = older[0].model_copy(update={"symbol": "ETH/USDT", "trade_id": "unrelated"})
    results = checked([older[0], other, older[1], *later], [second, first])
    assert [r["exit_id"] for r in results] == ["exit-first", "exit-second"]
    assert results[-1] == dict(exit_id="exit-second", closed_at=NOW.isoformat(), net=17.,
                               return_pct=8.4577, family="donchian", symbol=SYMBOL)
    assert "note" not in json.dumps(results, allow_nan=False)


def test_ordering_is_chronological_with_subsecond_fills():
    older, first = round_trip("first", NOW - timedelta(seconds=1))
    later, second = round_trip("second", NOW - timedelta(microseconds=1))
    later[0].timestamp = second.opened_at = NOW - timedelta(microseconds=2)
    results = checked([*older, *later], [second, first])
    assert [r["exit_id"] for r in results] == ["exit-first", "exit-second"]


@pytest.mark.parametrize("target, changes", [
    (0, {"mode": "live"}), (1, {"mode": "live"}), (0, {"action": "SELL"}),
    (1, {"action": "HOLD"}), (0, {"status": "SKIPPED"}), (1, {"status": "REJECTED"}),
    (0, {"symbol": "ETH/USDT"}), (1, {"quantity": 1}), (0, {"fee_paid": -1}),
    (1, {"fee_paid": 1}), (0, {"requested_price": float("nan")}),
    (0, {"fill_price": float("inf")}), (1, {"fill_price": None}),
    (0, {"realized_pnl": 2}), (1, {"realized_pnl": 19}), (1, {"strategy_id": "other"}),
    (1, {"strategy_family": None}), (0, {"timestamp": NOW}),
    (1, {"timestamp": NOW.replace(tzinfo=None)}), (1, {"timestamp": NOW - timedelta(minutes=1)}),
    (2, {"status": "open"}), (2, {"quantity": 3}), (2, {"entry_fee": 0}),
    (2, {"exit_trade_id": None}), (2, {"return_pct": None}), (2, {"return_pct": .084577}),
    (2, {"outcome": "loss"}), (2, {"success_label": 0}), (2, {"realized_pnl": 18}),
    (2, {"closed_at": None}), (2, {"symbol": "other"}), (2, {"strategy_family": None}),
])
def test_invalid_or_inconsistent_rows_cannot_be_learned(target, changes):
    orders, record = round_trip()
    rows = [*orders, record]
    rows[target] = rows[target].model_copy(update=changes)
    assert checked(rows[:2], rows[2:]) == []


def test_unknown_future_repeated_or_conflicting_fills_are_excluded():
    orders, record = round_trip()
    future, later = round_trip("future", NOW + timedelta(seconds=1))
    assert not checked(future, [later])
    assert not checked(orders[::-1], [record])
    assert not checked(orders[:1], [record])
    assert not checked(orders, [record, record])
    assert not checked(orders + orders[:1], [record])
    assert not checked([orders[0], future[0], orders[1]], [record])
    fake = record.model_copy(update={"memory_id":"other", "entry_trade_id":"different"})
    assert not checked(orders, [record, fake])
    forged = record.model_copy(update={"realized_pnl": 20., "return_pct": 9.9502})
    orders[1].realized_pnl = 20.
    assert not checked(orders, [forged])


@pytest.mark.parametrize("last", [59.6137, 66.0827])
def test_fractional_broker_round_trip_and_recovery_are_read_only(tmp_path, last):
    lake = LocalDataLake(tmp_path)
    limits = RiskLimits(max_daily_loss=.1, max_drawdown=.2, max_risk_per_trade=.02,
                        max_gross_exposure=.8, max_position_pct=.08, max_positions=4)
    broker = PaperBroker(lake, RiskManager(limits, .000001), 10000, 8, 3)
    genome = StrategyGenome()
    signal = TradeSignal(symbol=SYMBOL, strategy_id=genome.strategy_id, action=SignalAction.BUY,
                         confidence=1., reason="fixture")
    buy = broker.execute_signal(signal, 60.29123, genome)
    sell = broker.execute_signal(signal.model_copy(update={"action": SignalAction.SELL}), last, genome)
    assert not verified_outcomes(lake, SYMBOL, sell.timestamp)
    TradeMemoryService(lake).reconcile_fills(lake.load_trades())
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    [result] = verified_outcomes(lake, SYMBOL, sell.timestamp)
    assert result["net"] == sell.realized_pnl
    assert result["return_pct"] == round(sell.realized_pnl / round(buy.quantity * buy.fill_price + buy.fee_paid, 4) * 100, 4)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
