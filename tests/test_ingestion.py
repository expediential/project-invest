from __future__ import annotations

import asyncio
import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataIntegrityError, MarketDataProviderError
from project_invest.services.ingestion import MarketDataIngestionService
from project_invest.storage.data_lake import LocalDataLake


class _ProviderSpy:
    name = "spy"

    def __init__(self, candles: list[Candle] | None = None, error: Exception | None = None) -> None:
        self.candles = candles or []
        self.error = error
        self.calls = 0

    async def fetch_candles(self, symbol: str, interval: str, lookback_bars: int) -> list[Candle]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.candles


def _candle(symbol: str, minutes_ago: int) -> Candle:
    ts = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return Candle(
        symbol=symbol,
        timestamp=ts,
        open=100.0,
        high=101.0,
        low=99.5,
        close=100.5,
        volume=1200.0,
        data_source="spy",
    )


def test_ingestion_uses_fresh_cache_before_calling_provider(tmp_path: Path) -> None:
    storage = LocalDataLake(tmp_path / "lake")
    cached = [_candle("RELIANCE.NS", minutes_ago=6+i*5) for i in range(20)]
    provider = _ProviderSpy(candles=cached)
    service = MarketDataIngestionService(provider, storage)
    asyncio.run(service.ingest_symbol("RELIANCE.NS", "5m", 20))
    provider.error = AssertionError("provider should not be called when verified cache is fresh")

    provider_name, candles = asyncio.run(service.ingest_symbol("RELIANCE.NS", "5m", 20))

    assert provider_name == "cache"
    assert provider.calls == 1
    assert len(candles) == 20
    assert candles[0].symbol == "RELIANCE.NS"


def test_ingestion_falls_back_to_cache_when_provider_fails(tmp_path: Path) -> None:
    storage = LocalDataLake(tmp_path / "lake")
    stale_cached = [_candle("TCS.NS", minutes_ago=55).model_copy(update={"data_source":"spy"})]
    storage.store_candles("TCS.NS", "5m", stale_cached, stage="processed")
    provider = _ProviderSpy(error=MarketDataProviderError("Yahoo request failed with status 429"))
    service = MarketDataIngestionService(provider, storage)

    provider_name, candles = asyncio.run(service.ingest_symbol("TCS.NS", "5m", 20))

    assert provider_name == "cache"
    assert provider.calls == 1
    assert len(candles) == 1
    assert candles[0].symbol == "TCS.NS"
    assert "429" in service.last_fetch_errors[("TCS.NS", "5m")]


def test_forming_bar_is_not_saved_as_completed_and_restart_revalidates(tmp_path):
    storage = LocalDataLake(tmp_path / "lake")
    provider = _ProviderSpy([_candle("TCS.NS", 6), _candle("TCS.NS", 1)])
    service = MarketDataIngestionService(provider, storage)
    _, rows = asyncio.run(service.ingest_symbol("TCS.NS", "5m", 1))
    assert len(rows) == 1
    assert rows[0].timestamp == provider.candles[0].timestamp
    assert len(storage.load_candles("TCS.NS", "5m", stage="processed")) == 1
    restarted = MarketDataIngestionService(provider, storage)
    asyncio.run(restarted.ingest_symbol("TCS.NS", "5m", 1))
    assert provider.calls == 2


def test_conflicting_completed_bars_preserve_cache_until_clean_refresh(tmp_path):
    storage = LocalDataLake(tmp_path)
    original = _candle("ABC", 7)
    revised = original.model_copy(update={"volume": original.volume + 1})
    provider = _ProviderSpy([original, original])
    service = MarketDataIngestionService(provider, storage)
    assert asyncio.run(service.ingest_symbol("ABC", "5m", 2))[1] == [original]
    provider.candles = [original, revised]
    with pytest.raises(MarketDataIntegrityError, match="Conflicting observations"):
        asyncio.run(service.ingest_symbol("ABC", "5m", 2))
    assert storage.load_candles("ABC", "5m", stage="processed") == [original]
    assert ("ABC", "5m") in service.last_fetch_errors
    provider.candles = [revised]
    assert asyncio.run(service.ingest_symbol("ABC", "5m", 2))[1] == [revised]
    assert not service.last_fetch_errors


def test_outage_reads_only_completed_same_source_cache(tmp_path):
    storage = LocalDataLake(tmp_path)
    provider = _ProviderSpy(error=MarketDataProviderError("offline"))
    service = MarketDataIngestionService(provider,storage)
    forming = _candle("ABC",1).model_copy(update={"data_source":"spy"})
    foreign = _candle("ABC",6).model_copy(update={"data_source":"mock"})
    unknown = _candle("ABC",7).model_copy(update={"data_source":"unknown"})
    storage.store_candles("ABC","5m",[forming,foreign,unknown],"processed")
    with pytest.raises(MarketDataProviderError,match="offline"):
        asyncio.run(service.ingest_symbol("ABC","5m",10))
    observed = _candle("ABC",12).model_copy(update={"data_source":"spy"})
    storage.store_candles("ABC","5m",[observed],"raw")
    assert asyncio.run(service.ingest_symbol("ABC","5m",10)) == ("cache",[observed])
    provider.error = None
    provider.candles = [_candle("ABC",16)]
    assert asyncio.run(service.ingest_symbol("ABC","5m",10)) == ("cache",[observed])
    assert "older" in service.last_fetch_errors[("ABC","5m")]
    fresh = _candle("ABC",6).model_copy(update={"data_source":"spy"})
    provider.candles = [fresh,foreign]
    assert asyncio.run(service.ingest_symbol("ABC","5m",10)) == ("spy",[observed,fresh])
    assert not service.last_fetch_errors


def test_fetch_error_is_cleared_after_successful_refresh(tmp_path):
    storage = LocalDataLake(tmp_path / "lake")
    storage.store_candles("TCS.NS", "5m", [_candle("TCS.NS", 50).model_copy(update={"data_source":"spy"})], stage="processed")
    provider = _ProviderSpy(error=MarketDataProviderError("rate limited"))
    service = MarketDataIngestionService(provider, storage)
    asyncio.run(service.ingest_symbol("TCS.NS", "5m", 1))
    provider.error = None
    provider.candles = [_candle("TCS.NS", 6)]
    asyncio.run(service.ingest_symbol("TCS.NS", "5m", 1))
    assert not service.last_fetch_errors
    assert provider.calls == 2


def test_invalid_interval_never_reuses_five_minute_freshness(tmp_path):
    service = MarketDataIngestionService(_ProviderSpy(), LocalDataLake(tmp_path))
    for bad in ("0m", "5x", "", "-2h"):
        with pytest.raises(ValueError, match="interval"):
            asyncio.run(service.ingest_symbol("TEST", bad, 5))
    assert service._interval_to_timedelta("4h") == timedelta(hours=4)
