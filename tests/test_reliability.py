import asyncio
from datetime import datetime, timedelta, timezone
import multiprocessing
from pathlib import Path

import pytest

from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.domain.models import Candle, SignalAction, TradeSignal
from project_invest.services.ingestion import MarketDataIngestionService
from project_invest.storage.data_lake import LocalDataLake
from project_invest.storage.operation_lock import OperationBusyError, file_operation_lock


def _hold_lock(path, connection):
    with file_operation_lock(Path(path)):
        connection.send("acquired")
        connection.recv()


def test_process_lock_releases_after_owner_termination(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    path = tmp_path / "operation.lock"
    process = ctx.Process(target=_hold_lock, args=(str(path), child))
    process.start()
    try:
        assert parent.poll(15), "Child did not acquire lock"
        assert parent.recv() == "acquired"
        with pytest.raises(OperationBusyError):
            with file_operation_lock(path):
                pytest.fail("Two processes acquired the same lock")
    finally:
        process.terminate()
        process.join(10)
        parent.close()
        child.close()
    assert not process.is_alive()
    with file_operation_lock(path):
        assert path.exists()  # Persistent file is not persistent ownership.


def _container(tmp_path):
    return build_container(Settings(environment="test", market_data_provider="mock", allow_mock_data=True,
        data_root=tmp_path, use_market_universes=False, research_symbols=["TCS.NS"],
        trading_lookback_bars=80, population_size=6, generations=2))


def test_cycle_rejects_another_storage_owner_before_fetching(tmp_path, monkeypatch):
    container = _container(tmp_path)
    other = LocalDataLake(tmp_path)
    async def forbidden(*args):
        pytest.fail("A competing check must not fetch or execute")
    monkeypatch.setattr(container.ingestion, "ingest_symbol", forbidden)
    try:
        with other.exclusive_operation("paper-trading"):
            with pytest.raises(OperationBusyError):
                asyncio.run(container.trading_lab.run_cycle())
    finally:
        container.close()


def test_hold_cycles_record_history_and_deduplicate_symbols(tmp_path):
    container = _container(tmp_path)
    try:
        first = asyncio.run(container.trading_lab.run_cycle(["TCS.NS", "TCS.NS"]))
        initial_history = container.storage.load_portfolio_history()
        second = asyncio.run(container.trading_lab.run_cycle(["TCS.NS"]))
        assert len(first.results) == 1
        assert len(container.storage.load_portfolio_history()) == len(initial_history) + 1
        assert second.results[0].evolution.latest_signal.action == SignalAction.HOLD
        assert "No research results" in second.results[0].evolution.latest_signal.reason
        assert container.storage.load_portfolio().as_of == second.portfolio.as_of
        assert container.storage.load_trades() == []
    finally:
        container.close()


@pytest.mark.parametrize("stale", [False, True])
def test_hold_marks_positions_without_claiming_stale_quotes_are_fresh(tmp_path, monkeypatch, stale):
    from project_invest.domain.models import PortfolioSnapshot, Position
    container = _container(tmp_path)
    now = datetime.now(timezone.utc)
    original_time = now-timedelta(days=1)
    container.storage.save_active_strategy("TCS.NS", container.trading_lab._fallback_genome("TCS.NS").model_copy(update={"take_profit_pct":.25}))
    container.storage.save_portfolio(PortfolioSnapshot(as_of=original_time, starting_capital=1000,
        cash=900, total_equity=1000, open_exposure=100, positions={"TCS.NS": Position(
            symbol="TCS.NS", quantity=1, average_price=100, opened_at=original_time,
            last_price=100, last_price_at=original_time, strategy_id="s")}))
    bars = [_bar(now-timedelta(minutes=(30 if stale else 6)+5*(39-i)),
        open=105, high=106, low=104, close=105) for i in range(40)]
    async def ingest(*args):
        return "yahoo", bars
    monkeypatch.setattr(container.ingestion, "ingest_symbol", ingest)
    monkeypatch.setattr(container.signal_engine, "generate_signal", lambda *args, **kwargs: TradeSignal(
        symbol="TCS.NS", action=SignalAction.HOLD, confidence=0, reason="hold", strategy_id="s"))
    try:
        asyncio.run(container.trading_lab.run_cycle())
        portfolio = container.storage.load_portfolio()
        assert portfolio.positions["TCS.NS"].last_price == (100 if stale else 105)
        assert portfolio.positions["TCS.NS"].last_price_at == (original_time if stale else bars[-1].timestamp+timedelta(minutes=5))
        assert portfolio.total_equity == (1000 if stale else 1005)
    finally:
        container.close()


def test_research_cannot_execute(tmp_path):
    container = _container(tmp_path)
    try:
        with pytest.raises(ValueError, match="cannot execute"):
            asyncio.run(container.research_lab.run_cycle(execute_trades=True))
        assert container.storage.load_portfolio() is None
        assert container.storage.load_trades() == []
    finally:
        container.close()


def test_second_executor_cannot_fail_a_live_job_and_stop_records_failure(tmp_path):
    from project_invest.services.job_queue import LocalResearchJobExecutor
    from project_invest.domain.models import ResearchJob, ResearchJobStatus

    async def exercise():
        started = asyncio.Event()
        class Lab:
            async def run_cycle(self, symbols, execute_trades):
                started.set()
                await asyncio.Event().wait()
        storage = LocalDataLake(tmp_path)
        first = LocalResearchJobExecutor(storage, Lab())
        second = LocalResearchJobExecutor(LocalDataLake(tmp_path), Lab())
        job = ResearchJob()
        storage.create_job(job)
        await first.start()
        try:
            await asyncio.wait_for(started.wait(), 5)
            await first.start()  # Idempotent; must not recover its own active job.
            with pytest.raises(OperationBusyError):
                await second.start()
            assert storage.get_job(job.job_id).status == ResearchJobStatus.RUNNING
        finally:
            await first.stop()
        assert storage.get_job(job.job_id).status == ResearchJobStatus.FAILED
        await second.start()
        await second.stop()
    asyncio.run(exercise())


def _bar(ts, **updates):
    return Candle(symbol="TCS.NS", timestamp=ts, open=100, high=101, low=99, close=100,
        volume=10, data_source="yahoo").model_copy(update=updates)


def test_short_cache_fetches_and_refresh_preserves_longer_history(tmp_path):
    now = datetime.now(timezone.utc)
    storage = LocalDataLake(tmp_path)
    storage.store_candles("TCS.NS", "5m", [_bar(now-timedelta(minutes=1))], "processed")
    class Provider:
        name = "yahoo"
        calls = 0
        async def fetch_candles(self, symbol, interval, bars):
            self.calls += 1
            return [_bar(now-timedelta(minutes=i*5)) for i in range(40)]
    provider = Provider()
    service = MarketDataIngestionService(provider, storage)
    _, candles = asyncio.run(service.ingest_symbol("TCS.NS", "5m", 20))
    assert provider.calls == 1 and len(candles) == 20
    # The old forming cache row and the provider's unfinished row are excluded.
    assert len(storage.load_candles("TCS.NS", "5m", "processed")) == 39
    asyncio.run(service.ingest_symbol("TCS.NS", "5m", 5))
    assert provider.calls == 1
    assert len(storage.load_candles("TCS.NS", "5m", "processed")) == 39


@pytest.mark.parametrize("updates", [{"close": float("nan")}, {"volume": float("inf")},
    {"open": -1}, {"volume": -1}, {"high": 90}, {"low": 110},
    {"timestamp": datetime.now(timezone.utc)+timedelta(days=1)}, {"timestamp": datetime(2025,1,1)}])
def test_invalid_candles_are_rejected_not_repaired(tmp_path, updates):
    service = MarketDataIngestionService(object(), LocalDataLake(tmp_path))
    assert service._normalize([_bar(datetime.now(timezone.utc), **updates)]) == []


@pytest.mark.parametrize("source", ["unknown", "mock"])
def test_ingestion_cannot_relabel_observations_as_real(tmp_path, source):
    from project_invest.providers.base import MarketDataProviderError
    class Provider:
        name = "yahoo"
        async def fetch_candles(self, *args):
            return [_bar(datetime.now(timezone.utc)-timedelta(minutes=6), data_source=source)]
    service = MarketDataIngestionService(Provider(), LocalDataLake(tmp_path))
    with pytest.raises(MarketDataProviderError, match="no valid completed candles"):
        asyncio.run(service.ingest_symbol("TCS.NS", "5m", 1))


@pytest.mark.parametrize("price", [0, -1, float("nan"), float("inf")])
def test_invalid_execution_price_cannot_write_portfolio(tmp_path, price):
    container = _container(tmp_path)
    try:
        genome = container.trading_lab._fallback_genome("TCS.NS")
        signal = TradeSignal(symbol="TCS.NS", action=SignalAction.BUY, confidence=.8, reason="test", strategy_id=genome.strategy_id)
        with pytest.raises(ValueError, match="positive market price"):
            container.execution_engine.execute(signal, price, genome)
        assert container.storage.load_portfolio() is None
    finally:
        container.close()


def test_authenticated_api_rejects_overlap_then_completes_check(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import project_invest.api.app as api
    container = _container(tmp_path)
    container.settings.job_executor_enabled = False
    container.settings.runtime_monitor_enabled = False
    monkeypatch.setattr(api, "build_container", lambda _: container)
    from pydantic import SecretStr
    container.settings.api_auth_token = SecretStr("reliability-test-token")
    with TestClient(api.app) as client:
        headers = {"Authorization": "Bearer reliability-test-token"}
        assert client.post("/api/trading/run", json={}).status_code == 401
        with container.storage.exclusive_operation("paper-trading"):
            response = client.post("/api/trading/run", json={}, headers=headers)
            assert response.status_code == 409
        response = client.post("/api/trading/run", json={}, headers=headers)
        assert response.status_code == 200
        assert len(response.json()["results"]) == 1
        assert client.get("/api/portfolio/history").json()
        assert client.get("/api/trading/insights").json()["worker"]["state"] == "not_reported"
        from project_invest.domain.models import RuntimeComponentStatus, RuntimeComponentState
        now = datetime.now(timezone.utc)
        container.storage.save_runtime_status(RuntimeComponentStatus(component="trading_worker",
            state=RuntimeComponentState.IDLE, heartbeat_at=now, updated_at=now))
        assert client.get("/health").json()["trading_worker_running"] is True


def test_cached_portfolio_reads_authoritative_storage(tmp_path):
    from project_invest.storage.cached import CachedResearchStorage
    from project_invest.domain.models import PortfolioSnapshot
    class Cache:
        backend_name = "test-cache"
        def get(self, key):
            pytest.fail("Portfolio execution state must bypass the cache")
        def set(self, key, value):
            pytest.fail("No unused portfolio cache entry should be written")
    storage = CachedResearchStorage(LocalDataLake(tmp_path), Cache())
    portfolio = PortfolioSnapshot.bootstrap(1000)
    storage.save_portfolio(portfolio)
    assert storage.load_portfolio() == portfolio


def test_failed_api_startup_closes_monitor_and_storage(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import project_invest.api.app as api
    container = _container(tmp_path)
    container.settings.job_executor_enabled = True
    container.settings.runtime_monitor_enabled = True
    events = []
    class Monitor:
        async def start(self):
            events.append("started")
        async def stop(self):
            events.append("stopped")
    monkeypatch.setattr(api, "RuntimeMonitor", lambda **kwargs: Monitor())
    monkeypatch.setattr(api, "build_container", lambda _: container)
    original_close = container.close
    def close():
        events.append("closed")
        original_close()
    monkeypatch.setattr(container, "close", close)
    with container.storage.exclusive_operation("research-executor"):
        with pytest.raises(OperationBusyError):
            with TestClient(api.app):
                pytest.fail("Competing executor startup should have been rejected")
    assert events == ["started", "stopped", "closed"]
