from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite

from project_invest.domain.clock import utc_now
from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataIntegrityError, MarketDataProvider, MarketDataProviderError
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
        self._verified_windows: dict[tuple[str, str], list[Candle]] = {}

    async def ingest_symbol(self, symbol: str, interval: str, lookback_bars: int) -> tuple[str, list[Candle]]:
        if lookback_bars <= 0:
            raise ValueError("lookback_bars must be positive")
        provider_name = self.primary_provider.name
        step = self._interval_to_timedelta(interval)
        key = (symbol, interval)
        requires_witness = interval in getattr(self.primary_provider, "witness_intervals", {})
        verified = self._verified_windows.get(key, [])
        if (key not in self.last_fetch_errors and len(verified) >= lookback_bars
                and self._cache_is_fresh(verified, interval)):
            if requires_witness:
                try:
                    await self.primary_provider.verified_market_time()
                except MarketDataProviderError as exc:
                    self.last_fetch_errors[key] = str(exc)[:200]
                    raise
                # The clock probe may cross a candle boundary.
            if not requires_witness or self._cache_is_fresh(verified, interval):
                return "cache", [bar.model_copy(deep=True) for bar in verified[-lookback_bars:]]

        cached_candles = self._load_cached_candles(symbol, interval, provider_name, utc_now() - step)

        try:
            candles = await self.primary_provider.fetch_candles(symbol, interval, lookback_bars)
        except MarketDataIntegrityError as exc:
            self.last_fetch_errors[key] = str(exc)[:200]
            raise
        except MarketDataProviderError as primary_error:
            self.last_fetch_errors[key] = str(primary_error)[:200]
            if cached_candles and not requires_witness:
                return "cache", cached_candles[-lookback_bars:]

            raise MarketDataProviderError(f"{symbol} {interval}: {primary_error}") from primary_error

        if requires_witness and (not candles or any(bar.symbol != symbol or bar.data_source != provider_name for bar in candles)
                                 or not candles[-1].witness):
            self.last_fetch_errors[key] = "Missing decision-candle cross-check or unexpected market-data identity."
            raise MarketDataIntegrityError(self.last_fetch_errors[key])
        cutoff = utc_now() - step
        completed = [bar for bar in candles if bar.symbol == symbol and bar.data_source == provider_name
                     and bar.timestamp.utcoffset() is not None and bar.timestamp <= cutoff]
        try:
            normalized = self._normalize(completed, reject_conflicts=True)
        except MarketDataIntegrityError as exc:
            self.last_fetch_errors[key] = str(exc)
            raise
        if requires_witness and len(normalized) != len(candles):
            self.last_fetch_errors[key] = "Decision series contains an invalid, duplicate or unfinished candle."
            raise MarketDataIntegrityError(self.last_fetch_errors[key])
        if not normalized:
            self.last_fetch_errors[key] = "Provider returned no valid completed candles."
            raise MarketDataProviderError(f"{symbol} {interval}: provider returned no valid completed candles.")
        if cached_candles and normalized[-1].timestamp < cached_candles[-1].timestamp:
            self.last_fetch_errors[key] = "Provider returned an older completed candle than the cached observation."
            if requires_witness:
                raise MarketDataIntegrityError(self.last_fetch_errors[key])
            return "cache", cached_candles[-lookback_bars:]
        self.last_fetch_errors.pop(key, None)
        merged = self._normalize([*cached_candles, *normalized])
        self.candle_repository.store_candles(symbol, interval, merged, stage="raw")
        self.candle_repository.store_candles(symbol, interval, merged, stage="processed")
        result = (normalized if requires_witness else merged)[-lookback_bars:]
        self._verified_windows[key] = [bar.model_copy(deep=True) for bar in result]
        return provider_name, result

    def _normalize(self, candles: list[Candle], *, reject_conflicts: bool = False) -> list[Candle]:
        deduped: dict[datetime, Candle] = {}
        now = utc_now()
        for candle in candles:
            values = (candle.open, candle.high, candle.low, candle.close, candle.volume)
            if ("volume" not in candle.model_fields_set or not all(isfinite(value) for value in values)
                    or min(values[:4]) <= 0 or candle.volume < 0
                    or candle.high < max(candle.open, candle.close)
                    or candle.low > min(candle.open, candle.close)
                    or candle.timestamp.utcoffset() is None or candle.timestamp > now):
                continue
            if reject_conflicts and candle.timestamp in deduped and deduped[candle.timestamp] != candle:
                raise MarketDataIntegrityError(f"Conflicting observations for completed candle at {candle.timestamp.isoformat()}")
            deduped[candle.timestamp] = candle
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
        return step <= utc_now() - last_timestamp < step * 2

    def _interval_to_timedelta(self, interval: str) -> timedelta:
        units = {"m": 60, "h": 3600, "d": 86400}
        magnitude, unit = interval[:-1], interval[-1:]
        if unit not in units or not magnitude.isascii() or not magnitude.isdecimal() or int(magnitude) <= 0:
            raise ValueError("Use a positive minute, hour, or day candle interval")
        return timedelta(seconds=int(magnitude) * units[unit])
