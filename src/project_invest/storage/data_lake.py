from __future__ import annotations

import json
import os
import re
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from pydantic import TypeAdapter, ValidationError
from project_invest.storage.operation_lock import file_operation_lock

from project_invest.domain.models import (
    Candle,
    ExecutionOrder,
    FeatureRow,
    PortfolioHistorySnapshot,
    PortfolioSnapshot,
    ResearchCycleReport,
    ResearchEvent,
    ResearchJob,
    ResearchJobStatus,
    RuntimeComponentStatus,
    TradeMemoryRecord,
    TradeMemoryStatus,
    StrategyGenome,
    StrategyRegistryEntry,
    utc_now,
)


_portfolio_history = TypeAdapter(list[PortfolioHistorySnapshot])
_trade_history = TypeAdapter(list[ExecutionOrder])


class PaperLedgerError(ValueError):
    """An existing paper accounting file could not be verified."""


def _read_portfolio_history(path: Path) -> list[PortfolioHistorySnapshot]:
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return []
    try:
        rows = _portfolio_history.validate_json(content, strict=True)
    except ValidationError as exc:
        raise PaperLedgerError("Saved portfolio history contains invalid records.") from exc
    if len({row.snapshot_id for row in rows}) != len(rows):
        raise PaperLedgerError("Saved portfolio history contains repeated snapshot IDs.")
    return rows


class LocalDataLake:
    backend_name = "local"

    def exclusive_operation(self, name: str):
        return file_operation_lock(self.root / "state" / f"{self._sanitize(name)}.operation.lock")

    def __init__(self, root: Path) -> None:
        self.root = root
        for name in ("raw", "processed", "features", "reports", "state", "trades", "events", "trade_memory"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def _sanitize(self, value: str) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)

    def _write_json(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
        try:
            with temp_path.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            # Windows readers may briefly deny replacement. Retry just the
            # rename of the same flushed snapshot, never the operation itself.
            for attempt in range(6):
                try:
                    temp_path.replace(path)
                    return
                except OSError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 5:
                        raise
                    time.sleep(.01 * 2**attempt)
        except BaseException:
            with suppress(OSError):
                temp_path.unlink(missing_ok=True)
            raise

    def _read_json(self, path: Path, default: Any | None = None) -> Any:
        content = path.read_text(encoding="utf-8")
        content = content.replace("\x00", "")
        if not content.strip():
            return default
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            try:
                return self._recover_json_payload(content)
            except json.JSONDecodeError:
                if default is not None:
                    return default
                raise

    def _recover_json_payload(self, content: str) -> Any:
        decoder = json.JSONDecoder()
        index = 0
        recovered: list[Any] = []

        while index < len(content):
            while index < len(content) and content[index].isspace():
                index += 1
            if index >= len(content):
                break
            try:
                value, next_index = decoder.raw_decode(content, index)
            except json.JSONDecodeError:
                break
            recovered.append(value)
            index = next_index

        if not recovered:
            raise json.JSONDecodeError("Unable to recover JSON payload.", content, 0)

        if all(isinstance(item, list) for item in recovered):
            merged: list[Any] = []
            for item in recovered:
                merged.extend(item)
            return merged

        return recovered[-1]

    def _dataset_path(self, stage: str, symbol: str, interval: str) -> Path:
        safe_symbol = self._sanitize(symbol)
        safe_interval = self._sanitize(interval)
        return self.root / stage / f"{safe_symbol}-{safe_interval}.json"

    def _report_latest_path(self, stream: str) -> Path:
        safe_stream = self._sanitize(stream)
        if safe_stream == "research":
            return self.root / "reports" / "latest-research.json"
        return self.root / "reports" / f"latest-{safe_stream}.json"

    def _report_historical_path(self, stream: str, historical_name: str) -> Path:
        safe_stream = self._sanitize(stream)
        return self.root / "reports" / f"{safe_stream}-{historical_name}.json"

    def _acquire_lock(self, path: Path, timeout_seconds: float = 10.0):
        # OS ownership survives stale marker files and is released on process death.
        return file_operation_lock(path.with_name(f".{path.name}.process.lock"), timeout_seconds)

    def recover_paper_fill(self) -> None:
        with self.exclusive_operation("paper-ledger"):
            self._recover_paper_fill()

    def _recover_paper_fill(self) -> None:
        path = self.root / "state" / "paper-fill.pending.json"
        if not path.exists():
            return
        try:
            pending = json.loads(path.read_text(encoding="utf-8"))
            portfolio = PortfolioSnapshot.model_validate(pending["portfolio"])
            order = ExecutionOrder.model_validate(pending["order"])
            if not {"trade_id", "timestamp"} <= order.model_fields_set:
                raise ValueError("Missing persisted order identity or timestamp")
        except (ValueError, KeyError, TypeError) as exc:
            raise PaperLedgerError("Pending paper fill contains an invalid record.") from exc
        if not self._trade_recorded(order):
            self.save_portfolio(portfolio)
            self.append_trade(order)
        path.unlink()

    def commit_paper_fill(self, portfolio: PortfolioSnapshot, order: ExecutionOrder) -> None:
        with self.exclusive_operation("paper-ledger"):
            self._recover_paper_fill()
            if self._trade_recorded(order):
                return
            path = self.root / "state" / "paper-fill.pending.json"
            self._write_json(path, {"portfolio": portfolio.model_dump(mode="json"), "order": order.model_dump(mode="json")})
            self._recover_paper_fill()

    def store_candles(self, symbol: str, interval: str, candles: list[Candle], stage: str) -> None:
        path = self._dataset_path(stage, symbol, interval)
        payload = [candle.model_dump(mode="json") for candle in candles]
        self._write_json(path, payload)

    def load_candles(self, symbol: str, interval: str, stage: str) -> list[Candle]:
        path = self._dataset_path(stage, symbol, interval)
        if not path.exists():
            return []
        return [Candle.model_validate(item) for item in (self._read_json(path, default=[]) or [])]

    def store_features(self, symbol: str, interval: str, rows: list[FeatureRow]) -> None:
        path = self._dataset_path("features", symbol, interval)
        payload = [row.model_dump(mode="json") for row in rows]
        self._write_json(path, payload)

    def load_features(self, symbol: str, interval: str) -> list[FeatureRow]:
        path = self._dataset_path("features", symbol, interval)
        if not path.exists():
            return []
        return [FeatureRow.model_validate(item) for item in (self._read_json(path, default=[]) or [])]

    def save_portfolio(self, portfolio: PortfolioSnapshot) -> None:
        path = self.root / "state" / "portfolio.json"
        with self._acquire_lock(path):
            self._recover_portfolio_save(path)
            history = _read_portfolio_history(path.with_name("portfolio-history.json"))
            # Validate both sides before accepting a new write intent.
            self._read_portfolio(path)
            snapshot = PortfolioHistorySnapshot.from_portfolio(portfolio)
            self._write_json(path.with_name("portfolio.pending.json"), portfolio.model_dump(mode="json"))
            self._finish_portfolio_save(path, portfolio, history, snapshot)

    def _finish_portfolio_save(self, path: Path, portfolio: PortfolioSnapshot,
                               history: list[PortfolioHistorySnapshot], snapshot: PortfolioHistorySnapshot) -> None:
        # Capture time and ID belong to the observation, not the accounting values being retried.
        metadata = {"snapshot_id", "captured_at"}
        if not history or history[-1].model_dump(exclude=metadata) != snapshot.model_dump(exclude=metadata):
            history.append(snapshot)
            self._write_json(path.with_name("portfolio-history.json"), _portfolio_history.dump_python(history, mode="json"))
        self._write_json(path, portfolio.model_dump(mode="json"))
        path.with_name("portfolio.pending.json").unlink()

    def _recover_portfolio_save(self, path: Path) -> None:
        pending = self._read_portfolio(path.with_name("portfolio.pending.json"))
        if pending is not None:
            history = _read_portfolio_history(path.with_name("portfolio-history.json"))
            self._finish_portfolio_save(path, pending, history, PortfolioHistorySnapshot.from_portfolio(pending))

    def _recover_pending_mark(self, path: Path) -> None:
        if path.with_name("portfolio.pending.json").exists():
            with self._acquire_lock(path):
                self._recover_portfolio_save(path)

    def load_portfolio(self) -> PortfolioSnapshot | None:
        path = self.root / "state" / "portfolio.json"
        self._recover_pending_mark(path)
        return self._read_portfolio(path)

    def _read_portfolio(self, path: Path) -> PortfolioSnapshot | None:
        try:
            return PortfolioSnapshot.model_validate_json(path.read_bytes(), strict=True)
        except FileNotFoundError:
            return None
        except ValidationError as exc:
            raise PaperLedgerError("Saved portfolio state contains an invalid record.") from exc

    def load_portfolio_history(self, limit: int | None = None) -> list[PortfolioHistorySnapshot]:
        path = self.root / "state" / "portfolio-history.json"
        self._recover_pending_mark(path.with_name("portfolio.json"))
        snapshots = _read_portfolio_history(path)
        snapshots.sort(key=lambda item: (item.captured_at, item.snapshot_id))
        return snapshots if limit is None else snapshots[-limit:]

    def append_trade(self, trade: ExecutionOrder) -> None:
        path = self.root / "trades" / "history.json"
        with self._acquire_lock(path):
            orders = self.load_trades()
            if not self._trade_recorded(trade, orders):
                orders.append(trade)
                self._write_json(path, _trade_history.dump_python(orders, mode="json"))

    def _trade_recorded(self, trade: ExecutionOrder, orders: list[ExecutionOrder] | None = None) -> bool:
        if orders is None:
            orders = self.load_trades()
        for existing in orders:
            if existing.trade_id == trade.trade_id:
                if existing != trade:
                    raise PaperLedgerError(f"Conflicting duplicate trade id: {trade.trade_id}")
                return True
        return False

    def load_trades(self, limit: int | None = None) -> list[ExecutionOrder]:
        path = self.root / "trades" / "history.json"
        try:
            orders = _trade_history.validate_json(path.read_bytes(), strict=True)
        except FileNotFoundError:
            return []
        except ValidationError as exc:
            raise PaperLedgerError("Saved paper trade history contains invalid records.") from exc
        if any(not {"trade_id", "timestamp"} <= order.model_fields_set for order in orders):
            raise PaperLedgerError("Saved paper trade history is missing an order ID or timestamp.")
        if len({order.trade_id for order in orders}) != len(orders):
            raise PaperLedgerError("Saved paper trade history contains repeated order IDs.")
        return orders if limit is None else orders[-limit:]

    def save_latest_report(self, report: ResearchCycleReport, stream: str = "research") -> None:
        latest_path = self._report_latest_path(stream)
        historical_name = report.assign_archive_id().hex
        historical_path = self._report_historical_path(stream, historical_name)
        payload = report.model_dump(mode="json")
        with self._acquire_lock(latest_path):
            self._write_json(historical_path, payload)
            self._write_json(latest_path, payload)
            if stream == "research":
                self._write_json(self.root / "reports" / "latest.json", payload)

    def load_archived_report(self, report_id: UUID, stream: str = "research") -> ResearchCycleReport | None:
        path = self._report_historical_path(stream, report_id.hex)
        try:
            return ResearchCycleReport.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            return None

    def load_latest_report(self, stream: str = "research") -> ResearchCycleReport | None:
        path = self._report_latest_path(stream)
        if stream == "research" and not path.exists():
            legacy_path = self.root / "reports" / "latest.json"
            if legacy_path.exists():
                path = legacy_path
        if not path.exists():
            return None
        payload = self._read_json(path, default=None)
        if payload is None:
            return None
        return ResearchCycleReport.model_validate(payload)

    def append_event(self, event: ResearchEvent) -> None:
        path = self.root / "events" / "events.json"
        with self._acquire_lock(path):
            payload: list[dict[str, Any]] = []
            if path.exists():
                payload = self._read_json(path, default=[]) or []
            payload.append(event.model_dump(mode="json"))
            self._write_json(path, payload)

    def load_events(self, limit: int | None = None) -> list[ResearchEvent]:
        path = self.root / "events" / "events.json"
        if not path.exists():
            return []
        payload = [ResearchEvent.model_validate(item) for item in (self._read_json(path, default=[]) or [])]
        if limit is None:
            return payload
        return payload[-limit:]

    def save_trade_memory(self, record: TradeMemoryRecord) -> None:
        path = self.root / "trade_memory" / "history.json"
        with self._acquire_lock(path):
            payload: list[dict[str, Any]] = []
            if path.exists():
                payload = self._read_json(path, default=[]) or []
            updated = False
            for index, item in enumerate(payload):
                if item.get("memory_id") == record.memory_id:
                    payload[index] = record.model_dump(mode="json")
                    updated = True
                    break
            if not updated:
                payload.append(record.model_dump(mode="json"))
            self._write_json(path, payload)

    def load_trade_memory(self, limit: int | None = None) -> list[TradeMemoryRecord]:
        path = self.root / "trade_memory" / "history.json"
        if not path.exists():
            return []
        payload = [TradeMemoryRecord.model_validate(item) for item in (self._read_json(path, default=[]) or [])]
        if limit is None:
            return payload
        return payload[-limit:]

    def load_open_trade_memory(self, symbol: str) -> TradeMemoryRecord | None:
        records = self.load_trade_memory()
        for record in reversed(records):
            if record.symbol == symbol and record.status == TradeMemoryStatus.OPEN:
                return record
        return None

    def save_active_strategy(self, symbol: str, genome: StrategyGenome) -> None:
        safe_symbol = self._sanitize(symbol)
        path = self.root / "state" / "strategies" / f"{safe_symbol}.json"
        with self._acquire_lock(path):
            self._write_json(path, genome.model_dump(mode="json"))

    def load_active_strategy(self, symbol: str) -> StrategyGenome | None:
        safe_symbol = self._sanitize(symbol)
        path = self.root / "state" / "strategies" / f"{safe_symbol}.json"
        if not path.exists():
            return None
        payload = self._read_json(path, default=None)
        if payload is None:
            return None
        return StrategyGenome.model_validate(payload)

    def delete_active_strategy(self, symbol: str) -> None:
        safe_symbol = self._sanitize(symbol)
        path = self.root / "state" / "strategies" / f"{safe_symbol}.json"
        with self._acquire_lock(path):
            if path.exists():
                path.unlink()

    def save_strategy_registry(self, symbol: str, entries: list[StrategyRegistryEntry]) -> None:
        safe_symbol = self._sanitize(symbol)
        path = self.root / "state" / "strategy_registry" / f"{safe_symbol}.json"
        payload = [entry.model_dump(mode="json") for entry in entries]
        with self._acquire_lock(path):
            self._write_json(path, payload)

    def load_strategy_registry(self, symbol: str) -> list[StrategyRegistryEntry]:
        safe_symbol = self._sanitize(symbol)
        path = self.root / "state" / "strategy_registry" / f"{safe_symbol}.json"
        if not path.exists():
            return []
        return [StrategyRegistryEntry.model_validate(item) for item in (self._read_json(path, default=[]) or [])]

    def save_runtime_status(self, status: RuntimeComponentStatus) -> None:
        path = self.root / "state" / "runtime-status.json"
        with self._acquire_lock(path):
            current = self._read_json(path, default={}) if path.exists() else {}
            current[status.component] = status.model_dump(mode="json")
            self._write_json(path, current)

    def load_runtime_statuses(self) -> list[RuntimeComponentStatus]:
        path = self.root / "state" / "runtime-status.json"
        if not path.exists():
            return []
        payload = self._read_json(path, default={}) or {}
        if not isinstance(payload, dict):
            return []
        return [RuntimeComponentStatus.model_validate(item) for item in payload.values()]

    def create_job(self, job: ResearchJob) -> None:
        path = self.root / "state" / "jobs.json"
        with self._acquire_lock(path):
            jobs = self._read_json(path, default=[]) if path.exists() else []
            if any(item.get("job_id") == job.job_id for item in jobs):
                raise ValueError(f"Research job already exists: {job.job_id}")
            jobs.append(job.model_dump(mode="json"))
            self._write_json(path, jobs)

    def list_jobs(self, limit: int | None = None) -> list[ResearchJob]:
        path = self.root / "state" / "jobs.json"
        if not path.exists():
            return []
        jobs = [ResearchJob.model_validate(item) for item in (self._read_json(path, default=[]) or [])]
        jobs.sort(key=lambda item: (item.created_at, item.job_id))
        return jobs if limit is None else jobs[-limit:]

    def get_job(self, job_id: str) -> ResearchJob | None:
        return next((job for job in self.list_jobs() if job.job_id == job_id), None)

    def update_job(self, job: ResearchJob) -> None:
        path = self.root / "state" / "jobs.json"
        with self._acquire_lock(path):
            jobs = self._read_json(path, default=[]) if path.exists() else []
            for index, item in enumerate(jobs):
                if item.get("job_id") == job.job_id:
                    jobs[index] = job.model_dump(mode="json")
                    self._write_json(path, jobs)
                    return
            raise KeyError(f"Research job does not exist: {job.job_id}")

    def claim_next_job(self, worker_id: str) -> ResearchJob | None:
        path = self.root / "state" / "jobs.json"
        with self._acquire_lock(path):
            jobs = self._read_json(path, default=[]) if path.exists() else []
            for index, item in enumerate(jobs):
                job = ResearchJob.model_validate(item)
                if job.status != ResearchJobStatus.QUEUED or job.execution_backend != "local":
                    continue
                now = utc_now()
                job.status = ResearchJobStatus.RUNNING
                job.claimed_by = worker_id
                job.started_at = now
                job.heartbeat_at = now
                job.updated_at = now
                job.attempt_count += 1
                jobs[index] = job.model_dump(mode="json")
                self._write_json(path, jobs)
                return job
        return None

    def close(self) -> None:
        return None
