from __future__ import annotations

import asyncio
from pathlib import Path

from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.worker import _print_cycle
import pytest


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        environment="test",
        market_data_provider="mock",
        allow_mock_data=True,
        storage_backend="local",
        data_root=tmp_path / "lake",
        use_market_universes=False,
        research_symbols=["RELIANCE.NS"],
        execution_markets=["NSE"],
        sentiment_provider="neutral",
        sentiment_memory_enabled=True,
        research_interval="15m",
        trading_interval="5m",
        lookback_bars=80,
        trading_lookback_bars=80,
        confirmation_intervals=[],
        population_size=6,
        generations=2,
    )


def test_research_lab_cycle_runs_with_sentiment_memory_enabled(tmp_path: Path) -> None:
    container = build_container(_settings(tmp_path))
    try:
        report = asyncio.run(container.research_lab.run_cycle(["RELIANCE.NS"], execute_trades=False))
    finally:
        container.close()

    assert report.symbols == ["RELIANCE.NS"]
    assert len(report.results) == 1
    assert report.results[0].symbol == "RELIANCE.NS"


def test_queued_research_archive_survives_replacement_of_latest_report(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from project_invest.api.app import app
    from project_invest.services.job_queue import LocalResearchJobExecutor

    container = build_container(_settings(tmp_path))
    try:
        executor = LocalResearchJobExecutor(container.storage, container.research_lab)
        job = executor.submit_research(["RELIANCE.NS"])
        asyncio.run(executor._execute(container.storage.claim_next_job(executor.worker_id)))
        original = container.storage.load_latest_report()
        reference = container.storage.get_job(job.job_id).result_reference
        assert reference == f"research-report:{original.report_id}"
        paper = asyncio.run(container.trading_lab.run_cycle(["RELIANCE.NS"]))
        assert paper.research_snapshot_id == original.report_id
        replacement = original.model_copy(update={"report_id": None, "provider": "later"})
        container.storage.save_latest_report(replacement)
        assert original.report_id != replacement.report_id
        monkeypatch.setattr(app.state, "container", container, raising=False)
        client = TestClient(app)
        assert client.get("/api/trading/insights").json()["research_snapshot_id"] == str(original.report_id)
        assert client.get(f"/api/research/reports/{original.report_id}").json() == original.model_dump(mode="json")
        assert client.get("/api/research/latest").json()["report_id"] == str(replacement.report_id)
        assert client.get("/api/research/reports/00000000-0000-0000-0000-000000000000").status_code == 404
    finally:
        container.close()


def test_trading_lab_cycle_runs_with_sentiment_memory_enabled(tmp_path: Path) -> None:
    container = build_container(_settings(tmp_path))
    try:
        report = asyncio.run(container.trading_lab.run_cycle(["RELIANCE.NS"]))
    finally:
        container.close()

    assert report.symbols == ["RELIANCE.NS"]
    assert len(report.results) == 1
    assert report.results[0].symbol == "RELIANCE.NS"


def test_research_does_not_advance_a_symbol_on_confirmation_outage(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    settings.confirmation_intervals = ["1h"]
    container = build_container(settings)
    lab = container.research_lab
    fetch = lab.ingestion.ingest_symbol
    unavailable = {"OTHER.NS"}

    async def fetch_with_outage(symbol, interval, limit):
        source, rows = await fetch(symbol, interval, limit)
        if interval == "1h" and symbol in unavailable:
            lab.ingestion.last_fetch_errors[(symbol, interval)] = "connection lost"
            return "cache", rows
        return source, rows

    monkeypatch.setattr(lab.ingestion, "ingest_symbol", fetch_with_outage)
    try:
        report = asyncio.run(lab.run_cycle(["OTHER.NS", "RELIANCE.NS", "RELIANCE.NS"]))
        assert report.catalog_rounds == {"RELIANCE.NS": 1}
        assert report.symbol_data_errors == {"OTHER.NS": "1h: connection lost"}
        _print_cycle(report, "research_worker")
        output = capsys.readouterr().out
        assert "DATA UNAVAILABLE OTHER.NS" in output and "Research finished for RELIANCE.NS." in output

        check = asyncio.run(container.trading_lab.run_cycle(["OTHER.NS"]))
        order = check.results[0].latest_order
        assert order.status.value == "SKIPPED"
        assert "Latest research could not verify OTHER.NS data: 1h: connection lost" in order.note

        unavailable.add("RELIANCE.NS")
        with pytest.raises(MarketDataProviderError, match="all requested symbols"):
            asyncio.run(lab.run_cycle(report.symbols))
        assert lab.report_repository.load_latest_report(stream="research") == report
        unavailable.clear()
        recovered = asyncio.run(lab.run_cycle(report.symbols))
        assert recovered.catalog_rounds == {"OTHER.NS": 1, "RELIANCE.NS": 2}
        assert not recovered.symbol_data_errors
    finally:
        container.close()


def test_research_resumes_each_instrument_and_skips_failed_round(tmp_path, monkeypatch):
    config = _settings(tmp_path)
    symbol = "RELIANCE.NS"
    first = build_container(config)
    try:
        report = asyncio.run(first.research_lab.run_cycle([symbol]))
        initial = set(report.catalog_observations[symbol])
        assert len(initial) == 12
    finally:
        first.close()
    restored = build_container(config)
    try:
        asyncio.run(restored.research_lab.run_cycle(["OTHER.NS"]))
        with monkeypatch.context() as m:
            def fail(*args,**kwargs):
                raise RuntimeError("interrupted")
            m.setattr(restored.evolution_engine,"evolve",fail)
            with pytest.raises(RuntimeError,match="interrupted"):
                asyncio.run(restored.research_lab.run_cycle([symbol]))
        report = asyncio.run(restored.research_lab.run_cycle([symbol]))
        assert report.catalog_rounds == {symbol:2,"OTHER.NS":1}
        assert len(report.catalog_observations[symbol]) == 24
        batch = {e.genome.strategy_id for e in report.results[0].evolution.catalog_trials}
        assert len(batch)==12 and not batch.intersection(initial)
        assert all(v.promotion_approved is False and v.promotion_reason for v in report.catalog_observations[symbol].values())
        assert all(v.validation_trades is None for v in report.catalog_observations[symbol].values())
    finally:
        restored.close()
