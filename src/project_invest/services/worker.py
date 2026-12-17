from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from datetime import timedelta
from time import monotonic

from project_invest.domain.instruments import RESOLUTIONS
from project_invest.domain.models import (
    OrderStatus,
    ResearchCycleReport,
    RuntimeComponentState,
    RuntimeComponentStatus,
    utc_now,
)


def _print_cycle(report: ResearchCycleReport, component: str) -> None:
    stamp = report.finished_at.strftime("%H:%M:%S UTC")
    for symbol, reason in report.symbol_data_errors.items():
        print(f"[{stamp}] DATA UNAVAILABLE {symbol} | {reason}", flush=True)
    if component == "research_worker":
        completed = ", ".join(result.symbol for result in report.results)
        print(f"[{stamp}] Research finished for {completed}. The trading worker checks the new results automatically.", flush=True)
        return
    for result in report.results:
        order = result.latest_order
        if order.status == OrderStatus.FILLED:
            message = f"PAPER FILL {order.action.value} {order.quantity:g} {order.symbol} at {order.fill_price:g} | {order.trade_id}"
        else:
            message = f"NO FILL {result.symbol} | {order.action.value} / {order.status.value} | {order.note}"
        print(f"[{stamp}] {message}", flush=True)


class _WorkerStatusReporter:
    def __init__(self, storage, component):
        self.storage = storage
        self.status = RuntimeComponentStatus(
            component=component,
            state=RuntimeComponentState.STARTING,
            started_at=utc_now(),
            process_id=os.getpid(),
            restart_count=int(os.getenv("PROJECT_INVEST_WORKER_RESTART_COUNT", "0")),
        )

    def _save(self):
        if self.storage is not None:
            try:
                self.storage.save_runtime_status(self.status)
            except Exception as exc:
                print(
                    f"{self.status.component}: heartbeat write failed: {exc}",
                    flush=True,
                )

    def publish(self, state, **updates):
        now = utc_now()
        self.status = self.status.model_copy(
            update={"state": state, "updated_at": now, "heartbeat_at": now, **updates}
        )
        self._save()

    def heartbeat(self):
        self.publish(self.status.state)

    def succeeded(self, duration_seconds):
        self.publish(
            RuntimeComponentState.IDLE,
            last_success_at=utc_now(),
            last_error=None,
            last_error_at=None,
            cycle_started_at=None,
            last_cycle_duration_seconds=duration_seconds,
        )

    def failed(self, error, duration_seconds):
        self.publish(
            RuntimeComponentState.FAILED,
            last_error=str(error),
            last_error_at=utc_now(),
            cycle_started_at=None,
            last_cycle_duration_seconds=duration_seconds,
        )


class _BackgroundWorker:
    """One lifecycle for both roles: continuous heartbeats, retries and durable wakeups."""

    heartbeat_seconds = 15.0
    wake_poll_seconds = 5.0

    def __init__(
        self,
        lab,
        component,
        interval_seconds,
        symbols,
        run_lock=None,
        status_repository=None,
    ):
        self.lab = lab
        self.component = component
        self.interval_seconds = max(10, interval_seconds)
        self.symbols = symbols
        self.last_error = None
        self._stop_event = asyncio.Event()
        self._task = None
        self._run_lock = run_lock
        self._status = _WorkerStatusReporter(status_repository, component)
        self._storage = status_repository
        self._research_seen_at = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._status.publish(RuntimeComponentState.STARTING)
            self._task = asyncio.create_task(self._run())

    async def wait(self):
        if self._task is not None:
            await self._task

    async def stop(self):
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._status.publish(
            RuntimeComponentState.STOPPED, next_cycle_at=None, cycle_started_at=None
        )

    async def _heartbeats(self):
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            self._status.heartbeat()

    def _wake_reason(self):
        if self._storage is None:
            return None
        report = self._storage.load_latest_report(stream="research")
        if self.component == "trading_worker":
            if report and (
                self._research_seen_at is None
                or report.finished_at > self._research_seen_at
            ):
                return "research_updated"
        elif report:
            # A close during research remains pending for another cycle, without a duplicate queue job.
            for trade in self._storage.load_trade_memory():
                if (
                    trade.closed_at
                    and trade.exit_trade_id
                    and trade.symbol in self.symbols
                    and (
                        trade.closed_at > report.started_at
                        or trade.symbol not in report.symbols
                    )
                ):
                    return "completed_trade"
        return None

    async def _cycle(self):
        if self.component == "research_worker":
            return await self.lab.run_cycle(self.symbols, execute_trades=False)
        return await self.lab.run_cycle(self.symbols)

    def _success_schedule(self, report):
        return self.interval_seconds, "scheduled"

    async def _run(self):
        heartbeat = asyncio.create_task(self._heartbeats())
        failures = 0
        reason = "startup"
        try:
            while not self._stop_event.is_set():
                started = monotonic()
                self._status.publish(
                    RuntimeComponentState.RUNNING,
                    cycle_started_at=utc_now(),
                    next_cycle_at=None,
                    cycle_reason=reason,
                )
                try:
                    if self._storage is not None and self.component == "trading_worker":
                        report = self._storage.load_latest_report(stream="research")
                        self._research_seen_at = report.finished_at if report else None
                    if self._run_lock is None:
                        report = await self._cycle()
                    else:
                        async with self._run_lock:
                            report = await self._cycle()
                    failures = 0
                    self.last_error = None
                    self._status.succeeded(monotonic() - started)
                    delay, next_reason = self._success_schedule(report)
                except Exception as exc:
                    failures += 1
                    self.last_error = str(exc)
                    self._status.failed(exc, monotonic() - started)
                    delay = min(
                        self.interval_seconds, 60, 5 * 2 ** min(failures - 1, 4)
                    )
                    next_reason = "retry"
                    print(f"{self.component}: {exc}; retrying in {delay}s", flush=True)
                else:
                    if isinstance(report, ResearchCycleReport):
                        with suppress(OSError):
                            _print_cycle(report, self.component)
                due = monotonic() + delay
                self._status.publish(
                    self._status.status.state,
                    next_cycle_at=utc_now() + timedelta(seconds=delay),
                )
                reason = next_reason
                while not self._stop_event.is_set() and monotonic() < due:
                    try:
                        await asyncio.wait_for(
                            self._stop_event.wait(),
                            timeout=min(
                                self.wake_poll_seconds, max(0.001, due - monotonic())
                            ),
                        )
                    except asyncio.TimeoutError:
                        if not failures:
                            try:
                                wake = self._wake_reason()
                            except Exception as exc:
                                print(
                                    f"{self.component}: wakeup read failed: {exc}",
                                    flush=True,
                                )
                                wake = None
                            if wake:
                                reason = wake
                                break
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat


class BackgroundResearchWorker(_BackgroundWorker):
    def _success_schedule(self, report):
        regular = super()._success_schedule(report)
        if not getattr(report, "results", None) or self.lab.ingestion.primary_provider.name != "binance_public_spot":
            return regular
        # A successful pair must not send missing pairs to the six-hour queue.
        # Rebuild one coherent snapshot and back off during prolonged outages.
        if getattr(report, "symbol_data_errors", None):
            delay = min(self.interval_seconds, 900, 120 * 2 ** self._partial_retries)
            self._partial_retries = min(self._partial_retries + 1, 3)
            print(f"Research | Incomplete market data. Retrying in {delay}s.", flush=True)
            return delay, "partial_data_retry"
        self._partial_retries = 0
        if any(self.lab.promotion_gate.assess(candidate).approved
               for result in report.results for candidate in result.evolution.selection_candidates()):
            return regular
        confirmations = self.lab.multi_timeframe_gate
        intervals = [report.interval, *(confirmations.intervals if confirmations else [])]
        step = max(RESOLUTIONS[interval] for interval in intervals)
        # Rotate the research catalog after a new decision and confirmation bar can both be available.
        delay = step - utc_now().timestamp() % step + 2
        if delay >= self.interval_seconds:
            return regular
        print(f"Research | No validated entry yet. Checking the next candle window in {delay:.0f}s.", flush=True)
        return delay, "new_validation_window"

    def __init__(
        self,
        research_lab,
        interval_seconds,
        symbols,
        execute_trades=False,
        run_lock=None,
        status_repository=None,
    ):
        if execute_trades:
            raise ValueError("Research workers cannot execute trades")
        self._partial_retries = 0
        super().__init__(
            research_lab,
            "research_worker",
            interval_seconds,
            symbols,
            run_lock,
            status_repository,
        )


class BackgroundTradingWorker(_BackgroundWorker):
    def __init__(
        self,
        trading_lab,
        interval_seconds,
        symbols,
        run_lock=None,
        status_repository=None,
    ):
        super().__init__(
            trading_lab,
            "trading_worker",
            interval_seconds,
            symbols,
            run_lock,
            status_repository,
        )
