import asyncio
from datetime import timedelta
import multiprocessing
from pathlib import Path
from types import SimpleNamespace

import pytest

from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.domain.models import (
    RuntimeComponentState,
    RuntimeComponentStatus,
    SignalAction,
    StrategyGenome,
    TradeSignal,
    TradeMemoryStatus,
    utc_now,
)
from project_invest.services.worker import (
    BackgroundResearchWorker,
    BackgroundTradingWorker,
)
from project_invest.services.runtime_supervisor import ManagedProcess
from project_invest.storage.data_lake import LocalDataLake
from project_invest.storage.operation_lock import OperationBusyError


class WorkerStore:
    def __init__(self):
        self.statuses = []
        self.report = None
        self.trades = []

    def save_runtime_status(self, status):
        self.statuses.append(status)

    def load_latest_report(self, stream):
        return self.report

    def load_trade_memory(self):
        return self.trades


async def until(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(wait(), timeout=3)


def test_crypto_without_validated_entries_researches_the_next_closed_window(monkeypatch):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 12, 10, 45, tzinfo=timezone.utc)
    monkeypatch.setattr("project_invest.services.worker.utc_now", lambda: now)
    assessment = SimpleNamespace(approved=False)
    lab = SimpleNamespace(ingestion=SimpleNamespace(primary_provider=SimpleNamespace(name="binance_public_spot")),
                          promotion_gate=SimpleNamespace(assess=lambda candidate: assessment),
                          multi_timeframe_gate=SimpleNamespace(intervals=["1h"]))
    report = SimpleNamespace(interval="15m", results=[SimpleNamespace(
        evolution=SimpleNamespace(selection_candidates=lambda: [object()]))])
    worker = BackgroundResearchWorker(lab, 21600, ["BTC/USDT"])
    assert worker._success_schedule(report) == (902, "new_validation_window")
    assessment.approved = True
    assert worker._success_schedule(report) == (21600, "scheduled")
    report.symbol_data_errors = {"ETH/USDT": "confirmation unavailable"}
    for delay in (120, 240, 480, 900, 900):
        assert worker._success_schedule(report) == (delay, "partial_data_retry")
    report.symbol_data_errors = {}
    assert worker._success_schedule(report) == (21600, "scheduled")
    report.symbol_data_errors = {"SOL/USDT": "timeout"}
    assert worker._success_schedule(report) == (120, "partial_data_retry")
    report.symbol_data_errors = {}
    assessment.approved = False
    worker.interval_seconds = 60
    assert worker._success_schedule(report) == (60, "scheduled")


def test_idle_heartbeats_and_closed_trade_wakes_research_once():
    async def exercise():
        store = WorkerStore()
        calls = []

        async def cycle(symbols, execute_trades):
            assert execute_trades is False
            calls.append(utc_now())
            store.report = SimpleNamespace(
                started_at=calls[-1], finished_at=utc_now(), symbols=symbols
            )

        worker = BackgroundResearchWorker(
            SimpleNamespace(run_cycle=cycle),
            21600,
            ["BTC/USDT"],
            status_repository=store,
        )
        worker.heartbeat_seconds = worker.wake_poll_seconds = 0.01
        await worker.start()
        try:
            await until(
                lambda: (
                    sum(s.state == RuntimeComponentState.IDLE for s in store.statuses)
                    >= 4
                )
            )
            assert len(calls) == 1
            assert (
                store.statuses[-1].next_cycle_at
                and store.statuses[-1].last_cycle_duration_seconds is not None
            )
            store.trades.append(
                SimpleNamespace(
                    closed_at=utc_now(), exit_trade_id="closed-1", symbol="BTC/USDT"
                )
            )
            await until(lambda: len(calls) == 2)
            await asyncio.sleep(0.05)
            assert len(calls) == 2
            assert any(s.cycle_reason == "completed_trade" for s in store.statuses)
        finally:
            await worker.stop()

    asyncio.run(exercise())


def test_trade_closed_during_research_is_not_lost():
    async def exercise():
        store, calls, release = WorkerStore(), [], asyncio.Event()

        async def cycle(symbols, execute_trades):
            started = utc_now()
            calls.append(started)
            if len(calls) == 1:
                await release.wait()
            store.report = SimpleNamespace(
                started_at=started, finished_at=utc_now(), symbols=symbols
            )

        worker = BackgroundResearchWorker(
            SimpleNamespace(run_cycle=cycle),
            21600,
            ["BTC/USDT"],
            status_repository=store,
        )
        worker.wake_poll_seconds = 0.01
        await worker.start()
        try:
            await until(lambda: len(calls) == 1)
            store.trades.append(
                SimpleNamespace(
                    closed_at=utc_now(), exit_trade_id="closed-2", symbol="BTC/USDT"
                )
            )
            release.set()
            await until(lambda: len(calls) == 2)
        finally:
            await worker.stop()

    asyncio.run(exercise())


def test_research_completion_wakes_trading_and_transient_failure_retries():
    async def exercise():
        store, calls = WorkerStore(), []

        async def cycle(symbols):
            calls.append(utc_now())
            if len(calls) == 1:
                raise RuntimeError("temporary provider failure")

        worker = BackgroundTradingWorker(
            SimpleNamespace(run_cycle=cycle), 900, ["BTC/USDT"], status_repository=store
        )
        worker.interval_seconds = 0.02
        worker.wake_poll_seconds = 0.01
        await worker.start()
        try:
            await until(lambda: len(calls) == 2)
            worker.interval_seconds = 21600
            # Let the already scheduled short interval finish once, then wait on research.
            await until(lambda: len(calls) == 3)
            store.report = SimpleNamespace(finished_at=utc_now())
            await until(lambda: len(calls) == 4)
            assert worker.last_error is None
            assert any(s.cycle_reason == "research_updated" for s in store.statuses)
            assert any(s.state == RuntimeComponentState.FAILED for s in store.statuses)
        finally:
            await worker.stop()

    asyncio.run(exercise())


class FakeProcess:
    pid = None

    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode


@pytest.mark.parametrize("failure", ["exit", "heartbeat", "cycle_timeout"])
def test_supervisor_replaces_failed_worker_only_after_stop(monkeypatch, failure):
    import project_invest.services.runtime_supervisor as module

    now, base, started, stopped = [0.0], utc_now(), [], []
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    monkeypatch.setattr(module, "utc_now", lambda: base + timedelta(seconds=now[0]))

    def spawn(count):
        process = FakeProcess()
        started.append((process, count))
        return process

    def stop(process):
        stopped.append(process)
        process.returncode = -1

    manager = ManagedProcess(
        "trading_worker", spawn, stop, stale_seconds=120, cycle_timeout_seconds=60
    )
    manager.start()
    old = manager.process
    status = RuntimeComponentStatus(
        component="trading_worker",
        state=RuntimeComponentState.RUNNING,
        heartbeat_at=base + timedelta(seconds=1),
        cycle_started_at=base,
    )
    now[0] = 121
    if failure == "exit":
        old.returncode = 7
    elif failure == "cycle_timeout":
        status.heartbeat_at = base + timedelta(seconds=121)
    manager.tick(status)
    assert stopped == [old] and len(started) == 1
    manager.tick(status)
    assert len(started) == 1
    now[0] += 5
    manager.tick(status)
    assert len(started) == 2 and started[-1][1] == 1


def test_supervisor_never_starts_replacement_if_old_process_cannot_stop():
    started = []

    def spawn(count):
        started.append(count)
        return FakeProcess()

    manager = ManagedProcess("trading_worker", spawn, lambda process: None)
    manager.start()
    with pytest.raises(RuntimeError, match="old process has not stopped"):
        manager.stop()
    assert len(started) == 1


def test_windows_python_redirector_accepts_owned_child_heartbeat(monkeypatch):
    import project_invest.services.runtime_supervisor as module
    now, base = [0.0], utc_now()
    monkeypatch.setattr(module, 'monotonic', lambda: now[0])
    monkeypatch.setattr(module, 'utc_now', lambda: base+timedelta(seconds=now[0]))
    process = FakeProcess()
    process._invest_descendants = {(456, 0): SimpleNamespace(pid=456)}
    manager = ManagedProcess('trading_worker', lambda _: process, lambda _: pytest.fail('Healthy child was stopped'),
        stale_seconds=120, cycle_timeout_seconds=600)
    manager.start()
    now[0] = 300
    manager.tick(RuntimeComponentStatus(component='trading_worker', state=RuntimeComponentState.IDLE,
        process_id=456, heartbeat_at=base+timedelta(seconds=300)))
    assert manager.process is process and manager.restarts == 0


def _hold_storage_lock(root, channel):
    store = LocalDataLake(Path(root))
    with channel, store._acquire_lock(store.root / "state" / "portfolio.json"):
        channel.send("locked")
        channel.poll(None)  # Hold until terminated or the parent disconnects.


def test_storage_lock_recovers_after_process_is_killed(tmp_path):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_hold_storage_lock, args=(str(tmp_path), child))
    store = LocalDataLake(tmp_path)
    path = tmp_path / "state" / "portfolio.json"
    process.start()
    child.close()
    try:
        # Cold Windows imports can exceed ten seconds during parallel research.
        assert parent.poll(60), "Lock holder did not start"
        assert parent.recv() == "locked"
        with pytest.raises(OperationBusyError), store._acquire_lock(path, timeout_seconds=0):
            pytest.fail("Second owner acquired the held portfolio lock")
    finally:
        process.terminate()
        process.join(10)
        parent.close()
    assert process.exitcode not in (None, 0)
    with store._acquire_lock(path, timeout_seconds=0.1):
        pass


def container_at(root):
    return build_container(
        Settings(
            _env_file=None,
            environment="test",
            market_data_provider="mock",
            allow_mock_data=True,
            data_root=root,
            use_market_universes=False,
            research_symbols=["BTC/USDT"],
            execution_markets=["CRYPTO"],
            base_currency="USDT",
            paper_quantity_step=0.000001,
            population_size=6,
            generations=1,
            starting_capital=10000,
        )
    )


def test_interrupted_fill_recovers_cash_ledger_and_learning_once(tmp_path, monkeypatch):
    container = container_at(tmp_path)
    genome = StrategyGenome(strategy_id="recoverable-entry")

    def signal(action):
        return TradeSignal(
            symbol="BTC/USDT",
            action=action,
            confidence=0.8,
            reason="test",
            strategy_id=genome.strategy_id,
            candle_at=utc_now() - timedelta(minutes=15),
        )

    buy = container.execution_engine.execute(signal(SignalAction.BUY), 100000, genome)
    original_append = container.storage.append_trade

    def fail_after_portfolio(order):
        raise OSError("simulated process interruption before ledger append")

    monkeypatch.setattr(container.storage, "append_trade", fail_after_portfolio)
    with pytest.raises(OSError):
        container.execution_engine.execute(signal(SignalAction.SELL), 103000, genome)
    cash_after = container.storage.load_portfolio().cash
    monkeypatch.setattr(container.storage, "append_trade", original_append)
    container.close()
    restored = container_at(tmp_path)
    try:
        restored.execution_engine.recover()
        restored.execution_engine.recover()
        orders = restored.storage.load_trades()
        assert len(orders) == 2 and orders[0].trade_id == buy.trade_id
        assert restored.storage.load_portfolio().cash == cash_after
        assert cash_after == pytest.approx(10000 + orders[1].realized_pnl, abs=0.001)
        restored.trade_memory.reconcile_fills(orders)
        restored.trade_memory.reconcile_fills(orders)
        memories = restored.storage.load_trade_memory()
        assert len(memories) == 1 and memories[0].status == TradeMemoryStatus.CLOSED
        assert memories[0].strategy_family == genome.family
        assert not (tmp_path / "state" / "paper-fill.pending.json").exists()
    finally:
        restored.close()
