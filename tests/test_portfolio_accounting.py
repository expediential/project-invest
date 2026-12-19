from __future__ import annotations

import json

import pytest

from project_invest.domain.models import PortfolioSnapshot, SignalAction, StrategyGenome, TradeSignal
from project_invest.services.paper_trading import PaperBroker
from project_invest.services.portfolio_summary import PortfolioSummaryService
from project_invest.services.risk import RiskManager
from project_invest.domain.models import RiskLimits
from project_invest.storage.data_lake import LocalDataLake, PaperLedgerError


def _broker(tmp_path) -> tuple[PaperBroker, LocalDataLake]:
    storage = LocalDataLake(tmp_path / "lake")
    risk = RiskManager(
        RiskLimits(
            max_risk_per_trade=1.0,
            max_daily_loss=0.5,
            max_positions=5,
            max_gross_exposure=1.0,
            max_position_pct=1.0,
            max_drawdown=0.9,
        )
    )
    return (
        PaperBroker(
            portfolio_repository=storage,
            risk_manager=risk,
            starting_capital=1_000.0,
            slippage_bps=0.0,
            fee_bps=100.0,
        ),
        storage,
    )


def test_paper_portfolio_includes_entry_and_exit_fees_in_pnl(tmp_path) -> None:
    broker, storage = _broker(tmp_path)
    genome = StrategyGenome(
        strategy_id="fee-aware", risk_fraction=0.2, stop_loss_pct=0.02
    )
    buy = broker.execute_signal(
        TradeSignal(
            symbol="FEE",
            action=SignalAction.BUY,
            confidence=1.0,
            reason="enter",
            strategy_id=genome.strategy_id,
        ),
        market_price=100.0,
        genome=genome,
    )

    after_buy = storage.load_portfolio()
    assert after_buy is not None
    assert after_buy.total_equity == 998.0
    assert after_buy.daily_pnl == -2.0
    assert after_buy.positions["FEE"].entry_fee_paid == 2.0

    sell = broker.execute_signal(
        TradeSignal(
            symbol="FEE",
            action=SignalAction.SELL,
            confidence=1.0,
            reason="exit",
            strategy_id=genome.strategy_id,
        ),
        market_price=110.0,
        genome=genome,
    )

    portfolio = storage.load_portfolio()
    assert portfolio is not None
    assert buy.quantity == 2
    assert sell.realized_pnl == 15.8
    assert portfolio.total_equity == 1_015.8
    assert portfolio.realized_pnl == 15.8


def test_precise_spot_fill_reconciles_to_posted_cash_and_learning(tmp_path):
    from project_invest.services.trade_memory import TradeMemoryService

    broker, storage = _broker(tmp_path)
    broker.slippage_multiplier = .0008
    broker.fee_multiplier = .0003
    broker.risk_manager.quantity_step = .000001
    genome = StrategyGenome(risk_fraction=.2)
    signal = TradeSignal(symbol="SOL/USDT", action="BUY", confidence=.7,
                         reason="entry", strategy_id=genome.strategy_id)
    buy = broker.execute_signal(signal, .012347, genome)
    opened = storage.load_portfolio()
    assert buy.fill_price == .012347 * 1.0008
    assert opened.positions[signal.symbol].cost_basis == round(1000 - opened.cash, 4)
    assert PortfolioSummaryService().build(opened, [], 1000)["pnl_reconciliation_delta"] == 0
    sell = broker.execute_signal(signal.model_copy(update={"action": SignalAction.SELL}), .012368, genome)
    closed = storage.load_portfolio()
    assert sell.realized_pnl == closed.realized_pnl == round(closed.cash - 1000, 4) < 0
    TradeMemoryService(storage).reconcile_fills([buy, sell])
    [record] = storage.load_trade_memory()
    assert record.realized_pnl == sell.realized_pnl and record.outcome == "loss"


def test_portfolio_read_is_non_mutating_and_history_is_persisted(tmp_path) -> None:
    broker, storage = _broker(tmp_path)
    genome = StrategyGenome(
        strategy_id="read-only", risk_fraction=0.2, stop_loss_pct=0.02
    )
    broker.execute_signal(
        TradeSignal(
            symbol="READ",
            action=SignalAction.BUY,
            confidence=1.0,
            reason="enter",
            strategy_id=genome.strategy_id,
        ),
        market_price=100.0,
        genome=genome,
    )

    before = storage.load_portfolio()
    before_history = storage.load_portfolio_history()
    assert before is not None

    returned = broker.get_portfolio()

    assert returned == before
    assert storage.load_portfolio() == before
    assert storage.load_portfolio_history() == before_history
    assert len(before_history) == 2


def test_portfolio_summary_reconciles_accounting_and_position_values(tmp_path) -> None:
    broker, storage = _broker(tmp_path)
    genome = StrategyGenome(
        strategy_id="summary", risk_fraction=0.2, stop_loss_pct=0.02
    )
    broker.execute_signal(
        TradeSignal(
            symbol="SUMMARY",
            action=SignalAction.BUY,
            confidence=1.0,
            reason="enter",
            strategy_id=genome.strategy_id,
        ),
        market_price=100.0,
        genome=genome,
    )
    portfolio = broker.get_portfolio({"SUMMARY": 105.0})
    storage.save_portfolio(portfolio)

    summary = PortfolioSummaryService().build(
        storage.load_portfolio(),
        storage.load_portfolio_history(),
        starting_capital=1_000.0,
    )

    assert summary["total_pnl"] == 8.0
    assert summary["unrealized_pnl"] == 8.0
    assert summary["pnl_reconciliation_delta"] == 0.0
    assert summary["history_available"] is True
    assert summary["positions"][0]["market_value"] == 210.0


def test_local_trade_history_is_idempotent_by_trade_id(tmp_path) -> None:
    broker, storage = _broker(tmp_path)
    genome = StrategyGenome(strategy_id="dedupe", risk_fraction=0.2, stop_loss_pct=0.02)
    order = broker.execute_signal(
        TradeSignal(
            symbol="DEDUPE",
            action=SignalAction.BUY,
            confidence=1.0,
            reason="enter",
            strategy_id=genome.strategy_id,
        ),
        market_price=100.0,
        genome=genome,
    )

    storage.append_trade(order)

    assert [trade.trade_id for trade in storage.load_trades()] == [order.trade_id]
    portfolio = storage.load_portfolio()
    with pytest.raises(PaperLedgerError, match="Conflicting"):
        storage.commit_paper_fill(portfolio, order.model_copy(update={"quantity": order.quantity + 1}))
    path = storage.root / "trades" / "history.json"
    damaged = path.read_bytes() + b"broken"
    path.write_bytes(damaged)
    with pytest.raises(PaperLedgerError):
        storage.commit_paper_fill(portfolio, order)
    assert path.read_bytes() == damaged
    assert not (storage.root / "state" / "paper-fill.pending.json").exists()


@pytest.mark.parametrize("damage", ["truncated", "suffix", "nul", "empty", "null", "duplicate", "missing_id", "missing_time"])
def test_damaged_history_is_preserved_on_read_and_write(tmp_path, damage):
    storage = LocalDataLake(tmp_path)
    portfolio = PortfolioSnapshot.bootstrap(100)
    storage.save_portfolio(portfolio)
    path = tmp_path / "state" / "portfolio-history.json"
    original = path.read_bytes()
    rows = json.loads(original)
    if damage.startswith("missing"):
        del rows[0]["snapshot_id" if damage == "missing_id" else "captured_at"]
    damaged = {"truncated": original[:-1], "suffix": original + b"[]", "nul": original + b"\0",
               "empty": b"", "null": b"null", "duplicate": json.dumps(rows * 2).encode()}.get(
                   damage, json.dumps(rows).encode())
    path.write_bytes(damaged)
    with pytest.raises(PaperLedgerError):
        storage.load_portfolio_history()
    with pytest.raises(PaperLedgerError):
        storage.save_portfolio(portfolio.model_copy(update={"total_equity": 70.0}))
    assert path.read_bytes() == damaged
    assert storage.load_portfolio() == portfolio
    assert not (path.parent / "portfolio.pending.json").exists()


@pytest.mark.parametrize("interrupted_file", ["portfolio-history.json", "portfolio.json"])
def test_interrupted_mark_recovers_once_even_with_same_accounting_time(tmp_path, monkeypatch, interrupted_file):
    storage = LocalDataLake(tmp_path)
    original = PortfolioSnapshot.bootstrap(100)
    storage.save_portfolio(original)
    revised = original.model_copy(update={"cash": 90.0, "total_equity": 90.0})
    write = storage._write_json

    def interrupt(path, payload):
        if path.name == interrupted_file:
            raise OSError("simulated interrupted mark")
        write(path, payload)

    monkeypatch.setattr(storage, "_write_json", interrupt)
    with pytest.raises(OSError):
        storage.save_portfolio(revised)
    restarted = LocalDataLake(tmp_path)
    history = restarted.load_portfolio_history()
    assert restarted.load_portfolio() == revised
    assert [r.total_equity for r in history] == [100, 90]
    restarted.save_portfolio(revised)
    assert restarted.load_portfolio_history() == history
    assert not (tmp_path / "state" / "portfolio.pending.json").exists()
