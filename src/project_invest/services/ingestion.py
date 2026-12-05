from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import isfinite

from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataProvider, MarketDataProviderError
from project_invest.storage.repositories import CandleRepository


class MarketDataIngestionService:
    def __init__(
        self,
        primary_provider: MarketDataProvider,
        candle_repository: CandleRepository,
    ) -> None:
        self.primary_provider = primary_provider
        self.candle_repository = candle_repository
        self.last_fetch_errors: dict[tuple[str, str], str] = {}
        self._verified_intervals: set[tuple[str, str]] = set()

    async def ingest_symbol(self, symbol: str, interval: str, lookback_bars: int) -> tuple[str, list[Candle]]:
        if lookback_bars <= 0:
            raise ValueError("lookback_bars must be positive")
        provider_name = self.primary_provider.name
        step = self._interval_to_timedelta(interval)
        cached_candles = self._load_cached_candles(symbol, interval, provider_name, datetime.now(timezone.utc) - step)
        key = (symbol, interval)
        if (key in self._verified_intervals and key not in self.last_fetch_errors
                and len(cached_candles) >= lookback_bars and self._cache_is_fresh(cached_candles, interval)):
            return "cache", cached_candles[-lookback_bars:]

        try:
            candles = await self.primary_provider.fetch_candles(symbol, interval, lookback_bars)
        except MarketDataProviderError as primary_error:
            self.last_fetch_errors[key] = str(primary_error)[:200]
            if cached_candles:
                return "cache", cached_candles[-lookback_bars:]

            raise MarketDataProviderError(f"{symbol} {interval}: {primary_error}") from primary_error

        normalized = self._normalize([bar for bar in candles if bar.symbol == symbol
                                      and bar.data_source in (provider_name, "unknown")], provider_name)
        cutoff = datetime.now(timezone.utc) - step
        normalized = [bar for bar in normalized if bar.timestamp <= cutoff]
        if not normalized:
            self.last_fetch_errors[key] = "Provider returned no valid completed candles."
            raise MarketDataProviderError(f"{symbol} {interval}: provider returned no valid completed candles.")
        if cached_candles and normalized[-1].timestamp < cached_candles[-1].timestamp:
            self.last_fetch_errors[key] = "Provider returned an older completed candle than the cached observation."
            return "cache", cached_candles[-lookback_bars:]
        self.last_fetch_errors.pop(key, None)
        self._verified_intervals.add(key)
        merged = self._normalize([*cached_candles, *normalized])
        self.candle_repository.store_candles(symbol, interval, merged, stage="raw")
        self.candle_repository.store_candles(symbol, interval, merged, stage="processed")
        return provider_name, merged[-lookback_bars:]

    def _normalize(self, candles: list[Candle], provider_name: str | None = None) -> list[Candle]:
        deduped: dict[datetime, Candle] = {}
        now = datetime.now(timezone.utc)
        for candle in candles:
            values = (candle.open, candle.high, candle.low, candle.close, candle.volume)
            if ("volume" not in candle.model_fields_set or not all(isfinite(value) for value in values)
                    or min(values[:4]) <= 0 or candle.volume < 0
                    or candle.high < max(candle.open, candle.close)
                    or candle.low > min(candle.open, candle.close)
                    or candle.timestamp.utcoffset() is None or candle.timestamp > now):
                continue
            normalized = candle.model_copy(
                update={
                    "data_source": provider_name if candle.data_source == "unknown" and provider_name else candle.data_source,
                }
            )
            deduped[normalized.timestamp] = normalized
        return sorted(deduped.values(), key=lambda item: item.timestamp)

    def _load_cached_candles(self, symbol: str, interval: str, source: str, cutoff: datetime) -> list[Candle]:
        for stage in ("processed", "raw"):
            stored = self.candle_repository.load_candles(symbol, interval, stage=stage)
            matching = self._normalize([bar for bar in stored if bar.symbol == symbol and bar.data_source == source])
            completed = [bar for bar in matching if bar.timestamp <= cutoff]
            if completed:
                return completed
        return []

    def _cache_is_fresh(self, candles: list[Candle], interval: str) -> bool:
        if not candles:
            return False

        last_timestamp = candles[-1].timestamp
        step = self._interval_to_timedelta(interval)
        # Timestamps denote bar OPEN. A completed bar is current until the next
        # bar closes, then must be fetched again (including its final OHLCV).
        return step <= datetime.now(timezone.utc) - last_timestamp < step * 2

    def _interval_to_timedelta(self, interval: str) -> timedelta:
        if interval.endswith("m") and interval[:-1].isdigit():
            return timedelta(minutes=max(1, int(interval[:-1])))
        if interval.endswith("h") and interval[:-1].isdigit():
            return timedelta(hours=max(1, int(interval[:-1])))
        if interval.endswith("d") and interval[:-1].isdigit():
            return timedelta(days=max(1, int(interval[:-1])))
        return timedelta(minutes=5)
