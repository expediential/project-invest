from __future__ import annotations

import asyncio
from pathlib import Path

from project_invest.config import Settings
from project_invest.container import build_container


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


def test_trading_lab_cycle_runs_with_sentiment_memory_enabled(tmp_path: Path) -> None:
    container = build_container(_settings(tmp_path))
    try:
        report = asyncio.run(container.trading_lab.run_cycle(["RELIANCE.NS"]))
    finally:
        container.close()

    assert report.symbols == ["RELIANCE.NS"]
    assert len(report.results) == 1
    assert report.results[0].symbol == "RELIANCE.NS"


def test_research_resumes_each_instrument_and_skips_failed_round(tmp_path, monkeypatch):
    import pytest
    config = _settings(tmp_path)
    symbol = "RELIANCE.NS"
    first = build_container(config)
    try:
        report = asyncio.run(first.research_lab.run_cycle([symbol]))
        initial = set(report.catalog_observations[symbol])
        assert len(initial) == 10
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
        assert len(report.catalog_observations[symbol]) == 20
        batch = {e.genome.strategy_id for e in report.results[0].evolution.catalog_trials}
        assert len(batch)==10 and not batch.intersection(initial)
        assert all(v.promotion_approved is False and v.promotion_reason for v in report.catalog_observations[symbol].values())
        assert all(v.validation_trades is None for v in report.catalog_observations[symbol].values())
    finally:
        restored.close()
