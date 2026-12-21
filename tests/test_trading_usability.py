import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from project_invest.api.home import render_home
from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.domain.models import (Candle, TradeMemoryRecord, TradeMemoryStatus, StrategyFamily,
    ExecutionOrder, ExecutionMode, OrderStatus, SignalAction, ResearchEvent, StrategyEvaluation, StrategyGenome, BacktestMetrics)
from project_invest.services.trade_memory import TradeMemoryService
from project_invest.services.meta_strategy import MetaStrategySelector
from project_invest.storage.data_lake import LocalDataLake
from project_invest.domain.models import TradeSignal, MarketRegime
from project_invest.domain.instruments import RESOLUTIONS


def configured(tmp_path):
    return build_container(Settings(environment="test", market_data_provider="mock", allow_mock_data=True,
        data_root=tmp_path, use_market_universes=False, research_symbols=["TCS.NS"],
        confirmation_intervals=["30m", "1h"], trading_lookback_bars=80, population_size=6, generations=2))


def test_hold_does_not_download_confirmation_intervals(tmp_path):
    container = configured(tmp_path)
    calls = []
    original = container.ingestion.ingest_symbol
    async def capture(symbol, interval, bars):
        calls.append(interval)
        return await original(symbol, interval, bars)
    container.ingestion.ingest_symbol = capture
    report = asyncio.run(container.trading_lab.run_cycle(["TCS.NS"]))
    assert calls == ["5m"]  # Previously fetched 5m + 30m + 1h even when no strategy could buy.
    assert report.results[0].latest_order.status != OrderStatus.FILLED
    evolution = report.results[0].evolution
    assert evolution.champion.metrics is None and evolution.champion.validation_metrics is None
    legacy = evolution.model_dump()
    zeros = dict(total_return=0,sharpe_ratio=0,max_drawdown=0,win_rate=0,profit_factor=0,trades=0,final_equity=0)
    legacy["champion"].update(metrics=zeros, validation_metrics=zeros)
    assert type(evolution).model_validate(legacy).champion.metrics is None
    assert container.storage.load_strategy_registry("TCS.NS") == []
    summary = container.analytics.build_summary(report,[])
    assert summary["top_strategies"] == [] and summary["allocation_plan"] == {}
    assert container.trading_lab.last_cycle_diagnostics["confirmation_requests"] == 0
    container.close()


def test_duplicate_in_process_cycle_is_rejected(tmp_path):
    container = configured(tmp_path)
    async def exercise():
        async with container.trading_lab._cycle_lock:
            with pytest.raises(RuntimeError, match="already running"):
                await container.trading_lab.run_cycle()
    asyncio.run(exercise())
    container.close()


def test_completed_candle_filter(tmp_path):
    container = configured(tmp_path)
    now = datetime.now(timezone.utc)
    candles = [Candle(symbol="TCS.NS", timestamp=now-timedelta(minutes=minutes),open=100,high=101,low=99,close=100,volume=1,data_source="yahoo") for minutes in (10, 1, -1)]
    assert container.trading_lab._completed_candles(candles, "5m") == candles[:1]
    container.close()


@pytest.mark.parametrize("family", [StrategyFamily.TREND_FOLLOWING, StrategyFamily.DONCHIAN])
def test_closed_outcome_learning_is_bounded_and_excludes_future(tmp_path, family):
    store = LocalDataLake(tmp_path)
    now = datetime.now(timezone.utc)
    for i in range(5):
        store.save_trade_memory(TradeMemoryRecord(symbol="TCS.NS", strategy_id="strategy", strategy_family=family,
            entry_trade_id=f"entry{i}", exit_trade_id=f"exit{i}", status=TradeMemoryStatus.CLOSED,
            opened_at=now-timedelta(days=2), closed_at=now-timedelta(days=1) if i<4 else now+timedelta(days=1),
            quantity=1, entry_price=100, realized_pnl=10 if i<4 else -10000, return_pct=10 if i<4 else -10000))
    bias = TradeMemoryService(store).outcome_bias("TCS.NS", now)
    assert 0 < bias[family.value] <= .15
    assert TradeMemoryService(store).outcome_bias("OTHER.NS", now) == {}
    assert TradeMemoryService(store).outcome_bias("TCS.NS", now, min_records=6) == {}

    for i in range(4):
        store.save_trade_memory(TradeMemoryRecord(symbol="TCS.NS",strategy_id="other-variant",strategy_family=family,
            entry_trade_id=f"other-entry{i}",exit_trade_id=f"other-exit{i}",status=TradeMemoryStatus.CLOSED,
            opened_at=now-timedelta(days=2),closed_at=now-timedelta(days=1),quantity=1,entry_price=100,
            realized_pnl=-10,return_pct=-10))
    families, exact = TradeMemoryService(store).outcome_bias_groups("TCS.NS",now)
    assert families[family.value] == 0 and exact["strategy"] > 0 > exact["other-variant"]
    metrics = BacktestMetrics(total_return=.01,sharpe_ratio=1,max_drawdown=.02,win_rate=.5,
        profit_factor=1.2,trades=10,final_equity=101)
    candidates = [StrategyEvaluation(genome=StrategyGenome(strategy_id=key,family=family),metrics=metrics,score=.1)
                  for key in ("other-variant","strategy")]
    winner,_ = MetaStrategySelector().select(candidates,[],None,strategy_bias=exact)
    assert winner.genome.strategy_id == "strategy"


def test_replayed_fill_does_not_duplicate_learning(tmp_path):
    store = LocalDataLake(tmp_path)
    memory = TradeMemoryService(store)
    order = ExecutionOrder(trade_id="same",mode=ExecutionMode.PAPER,symbol="TCS.NS",action=SignalAction.BUY,
        status=OrderStatus.FILLED,quantity=1,requested_price=100,fill_price=100,fee_paid=.1,note="test",strategy_id="s")
    event = ResearchEvent(symbol="TCS.NS",strategy_id="s",signal_action=SignalAction.BUY,signal_confidence=.5,
        signal_reason="test",order_action=SignalAction.BUY,order_status=OrderStatus.FILLED,price=100)
    a, b = memory.capture(event,order), memory.capture(event,order)
    assert a.memory_id == b.memory_id
    assert len(store.load_trade_memory()) == 1


def test_learning_changes_selection_without_changing_base_evidence():
    metrics = BacktestMetrics(total_return=.1,sharpe_ratio=1,max_drawdown=.01,win_rate=.6,profit_factor=2,trades=30,final_equity=110)
    a = StrategyEvaluation(genome=StrategyGenome(strategy_id="a",family=StrategyFamily.TREND_FOLLOWING), metrics=metrics,score=.5)
    b = StrategyEvaluation(genome=StrategyGenome(strategy_id="b",family=StrategyFamily.MEAN_REVERSION), metrics=metrics,score=.49)
    selector = MetaStrategySelector()
    assert selector.select([a,b],[],None)[0].genome.strategy_id == "a"
    winner,reason = selector.select([a,b],[],None,{"trend_following":-.1,"mean_reversion":.1})
    assert winner.genome.strategy_id == "b" and "outcome evidence" in reason
    assert a.score == .5


def test_home_connects_real_views_and_failure_boundaries():
    html = render_home("<Invest>", True)
    assert "&lt;Invest&gt;" in html
    for path in ("/api/portfolio/summary", "/api/trading/insights", "/api/events", "/api/jobs", "/research", "/terminal"):
        assert path in html
    assert "Promise.allSettled" in html and "AbortSignal.timeout" in html
    assert "No decisions recorded" in html and "simulated" in html


@pytest.mark.parametrize("failure", [None, "exception", "cached_after_failure"])
def test_buy_confirmation_is_concurrent_and_fails_closed(tmp_path, monkeypatch, failure):
    from types import SimpleNamespace
    container = configured(tmp_path)
    lab = container.trading_lab
    monkeypatch.setattr(lab.report_repository, "load_latest_report", lambda stream: SimpleNamespace(
        results=[SimpleNamespace(symbol="TCS.NS", evolution=lab._fallback_evolution("TCS.NS"))]))
    active = 0
    peak = 0
    calls = []

    async def ingest(symbol, interval, bars):
        nonlocal active, peak
        calls.append(interval)
        if interval != "5m":
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            if failure == "cached_after_failure" and interval == "30m":
                lab.ingestion.last_fetch_errors[(symbol,interval)] = "provider timeout"
            if failure == "exception" and interval == "30m":
                raise ValueError("Provider unavailable")
        now = datetime.now(timezone.utc)
        return "mock", [Candle(symbol=symbol, timestamp=now-timedelta(seconds=RESOLUTIONS[interval]*(60-i)),
            open=100+i, high=101+i, low=99+i, close=100+i, volume=100, data_source="mock") for i in range(60)]

    # Isolate confirmation behavior; promotion itself is covered in test_strategy_promotion.
    monkeypatch.setattr(lab.ingestion, "ingest_symbol", ingest)
    monkeypatch.setattr(lab.signal_engine, "generate_signal", lambda genome, candles, has_position: TradeSignal(
        symbol="TCS.NS", action=SignalAction.BUY, confidence=.8, reason="Test entry", strategy_id=genome.strategy_id))
    monkeypatch.setattr(lab.promotion_gate, "apply", lambda selected, signal: signal)
    report = asyncio.run(lab.run_cycle(["TCS.NS"]))
    assert sorted(calls) == ["1h", "30m", "5m"]
    assert peak == 2
    signal = report.results[0].evolution.latest_signal
    assert signal.candle_at == report.results[0].latest_order.candle_at
    assert signal.candle_source == "mock" and signal.candle_interval == "5m"
    if failure:
        assert signal.action == SignalAction.HOLD
        assert "Confirmation data unavailable" in signal.reason
        assert report.results[0].latest_order.status != OrderStatus.FILLED
        assert report.results[0].latest_order.fill_price is None
    else:
        assert signal.action == SignalAction.BUY
    container.close()


def test_negative_score_penalty_does_not_improve_rank():
    metrics = BacktestMetrics(total_return=-.1, sharpe_ratio=-1, max_drawdown=.1,
        win_rate=.2, profit_factor=.5, trades=30, final_equity=90)
    trend = StrategyEvaluation(genome=StrategyGenome(strategy_id="trend", family=StrategyFamily.TREND_FOLLOWING), metrics=metrics, score=-.5)
    mean = StrategyEvaluation(genome=StrategyGenome(strategy_id="mean", family=StrategyFamily.MEAN_REVERSION), metrics=metrics, score=-.5)
    selected, _ = MetaStrategySelector().select([trend, mean], [], MarketRegime.TRENDING)
    assert selected.genome.strategy_id == "trend"


def test_insights_exclude_future_and_duplicate_outcomes(tmp_path):
    from types import SimpleNamespace
    from project_invest.api.app import trading_insights

    container = configured(tmp_path)
    now = datetime.now(timezone.utc)
    past = TradeMemoryRecord(symbol="TCS.NS", strategy_id="s", entry_trade_id="e", exit_trade_id="x",
        status=TradeMemoryStatus.CLOSED, opened_at=now-timedelta(days=2), closed_at=now-timedelta(days=1),
        quantity=1, entry_price=100, realized_pnl=5, return_pct=5)
    future = past.model_copy(update={"entry_trade_id": "future", "closed_at": now+timedelta(days=1)})
    container.storage.load_trade_memory = lambda limit: [past, past, future]
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(container=container)))
    result = trading_insights(request)
    assert result["closed_trades"] == 1 and result["win_rate"] == 1
    assert result["last_cycle_at"] is None
    container.close()


@pytest.mark.parametrize("change", ["shared_exit", "naive", "reverse", "nonfinite", "same_fill"])
def test_insights_ignore_unusable_close_records(tmp_path, change):
    from types import SimpleNamespace
    from project_invest.api.app import trading_insights

    container = configured(tmp_path)
    now = datetime.now(timezone.utc)
    first = TradeMemoryRecord(symbol="SOL/USDT", strategy_id="s", strategy_family=StrategyFamily.DONCHIAN,
        entry_trade_id="entry", exit_trade_id="exit",
        status=TradeMemoryStatus.CLOSED, opened_at=now-timedelta(days=2), closed_at=now-timedelta(days=1),
        quantity=1, entry_price=100, realized_pnl=5, return_pct=5)
    updates = {"entry_trade_id": "other", "exit_trade_id": "other-exit", "realized_pnl": -2}
    updates.update({
        "shared_exit": {"exit_trade_id": "exit"},
        "naive": {"closed_at": now.replace(tzinfo=None)},
        "reverse": {"opened_at": now},
        "nonfinite": {"realized_pnl": float("nan")},
        "same_fill": {"exit_trade_id": "other"},
    }[change])
    container.storage.load_trade_memory = lambda limit: [first, first.model_copy(update=updates)]
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(container=container)))
    result = trading_insights(request)
    bias = TradeMemoryService(container.storage).outcome_bias("SOL/USDT", now, min_records=1)
    if change == "shared_exit":
        # Neither conflicting record can be trusted, regardless of input order.
        assert result["closed_trades"] == 0 and result["win_rate"] is None and not bias
    else:
        assert result["closed_trades"] == 1 and result["win_rate"] == 1
        assert bias == {"donchian": 5/1100}
    container.close()


@pytest.mark.parametrize("fetch_failure", [False, True])
def test_closed_session_or_failed_refresh_does_not_execute_exit(tmp_path, monkeypatch, fetch_failure):
    container = configured(tmp_path)
    genome = StrategyGenome(strategy_id="held")
    bought = container.execution_engine.execute(TradeSignal(symbol="TCS.NS", action=SignalAction.BUY,
        confidence=1, strategy_id="held", reason="fixture"), 100, genome)
    assert bought.status == OrderStatus.FILLED
    now = datetime.now(timezone.utc)
    rows = [Candle(symbol="TCS.NS", timestamp=now-timedelta(minutes=(6 if fetch_failure else 60)+i*5),
        open=100, high=101, low=99, close=100, volume=1, data_source="yahoo") for i in range(80)][::-1]
    async def ingest(*args):
        if fetch_failure:
            container.ingestion.last_fetch_errors[("TCS.NS", "5m")] = "provider rate limit"
        return "cache", rows
    monkeypatch.setattr(container.ingestion, "ingest_symbol", ingest)
    container.ingestion.primary_provider.market_states = {"TCS.NS": "closed"}
    monkeypatch.setattr(container.signal_engine, "generate_signal", lambda *args, **kwargs:
        TradeSignal(symbol="TCS.NS", action=SignalAction.SELL, confidence=1, strategy_id="held", reason="fixture"))
    report = asyncio.run(container.trading_lab.run_cycle(["TCS.NS"]))
    order = report.results[0].latest_order
    assert order.status != OrderStatus.FILLED
    assert ("refresh failed" if fetch_failure else "session is closed") in order.note
    assert "TCS.NS" in container.execution_engine.get_portfolio().positions
    container.close()
