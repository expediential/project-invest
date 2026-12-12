from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from math import ceil, isfinite

import httpx

from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataIntegrityError, MarketDataProviderError
from project_invest.services.market_quotes import MarketQuote


class YahooFinanceProvider:
    name = "yahoo"

    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self.timeout_seconds = timeout_seconds
        self.market_states = {}
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/134.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://finance.yahoo.com",
            "Referer": "https://finance.yahoo.com/",
        }

    @staticmethod
    def _market_state(meta):
        periods = meta.get("currentTradingPeriod")
        if periods is None:
            return "unknown"
        if not isinstance(periods, dict):
            raise MarketDataIntegrityError("Invalid Yahoo trading periods")
        regular = periods.get("regular")
        if regular is None:
            return "unknown"
        if not isinstance(regular, dict):
            raise MarketDataIntegrityError("Invalid Yahoo regular session")
        start, end = regular.get("start"), regular.get("end")
        if start is None and end is None:
            return "unknown"
        if type(start) not in (int, float) or type(end) not in (int, float) or not 0 < start < end < float("inf"):
            raise MarketDataIntegrityError("Invalid Yahoo regular-session timestamps")
        return "open" if start <= datetime.now(timezone.utc).timestamp() < end else "closed"

    @staticmethod
    def _chart_result(payload, symbol):
        chart = payload.get("chart")
        if not isinstance(chart, dict):
            raise MarketDataIntegrityError("Invalid Yahoo chart response")
        if chart.get("error"):
            raise MarketDataProviderError(str(chart["error"]))
        results = chart.get("result")
        if not results:
            raise MarketDataProviderError(f"No Yahoo data returned for {symbol}.")
        if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
            raise MarketDataIntegrityError("Invalid Yahoo chart results")
        meta = results[0].get("meta")
        identity = meta.get("symbol") if isinstance(meta, dict) else None
        if not isinstance(identity, str) or identity.upper() != symbol.upper():
            raise MarketDataIntegrityError("Yahoo chart symbol mismatch")
        return results[0]

    async def fetch_quote(self, symbol: str) -> MarketQuote:
        payload = await self._fetch_payload(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            {"interval": "1m", "range": "1d", "includePrePost": "false"})
        meta = self._chart_result(payload, symbol)["meta"]
        stamp = meta.get("regularMarketTime")
        currency = meta.get("currency")
        if type(stamp) not in (int, float) or stamp <= 0 or not isinstance(currency, str) or not currency.strip():
            raise MarketDataIntegrityError("Invalid Yahoo quote timestamp or currency")
        state = self._market_state(meta)
        price = meta.get("regularMarketPrice")
        if isinstance(price, bool):
            raise MarketDataIntegrityError("Invalid Yahoo regular-market price")
        try:
            quote = MarketQuote(symbol=symbol, price=price, currency=currency, source=self.name,
                observed_at=datetime.fromtimestamp(stamp, timezone.utc), market_state=state,
                note="Yahoo regular-session quote; exchange/provider delays may apply.")
        except (ValueError, OverflowError, OSError) as exc:
            raise MarketDataIntegrityError("Invalid Yahoo regular-market quote") from exc
        self.market_states[symbol] = state
        return quote

    async def fetch_candles(self, symbol: str, interval: str, lookback_bars: int) -> list[Candle]:
        now = datetime.now(timezone.utc)
        history_window = self._history_window(interval, lookback_bars)
        period1 = int((now - history_window).timestamp())
        period2 = int(now.timestamp())

        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        params = {
            "period1": period1,
            "period2": period2,
            "interval": interval,
            "includePrePost": "false",
            "events": "div,splits",
        }

        payload = await self._fetch_payload(url, params)

        result = self._chart_result(payload, symbol)
        meta = result["meta"]
        state = self._market_state(meta)
        timestamps = result.get("timestamp")
        if timestamps is None or timestamps == []:
            raise MarketDataProviderError(f"Yahoo returned no candle timestamps for {symbol}.")
        indicators = result.get("indicators")
        quotes = indicators.get("quote") if isinstance(indicators, dict) else None
        if not isinstance(timestamps, list) or not isinstance(quotes, list) or len(quotes) != 1 or not isinstance(quotes[0], dict):
            raise MarketDataIntegrityError("Invalid Yahoo candle series")
        columns = [quotes[0].get(key) for key in ("open", "high", "low", "close", "volume")]
        if any(not isinstance(column, list) or len(column) != len(timestamps) for column in columns):
            raise MarketDataIntegrityError("Yahoo candle columns must align with the timestamps")

        candles: list[Candle] = []
        for ts, *prices in zip(timestamps, *columns, strict=True):
            if ts is None or None in prices:
                continue
            if type(ts) not in (int, float) or any(isinstance(value, bool) for value in prices):
                raise MarketDataIntegrityError("Invalid Yahoo candle timestamp or value")
            try:
                open_price, high_price, low_price, close_price, volume = map(float, prices)
                timestamp = datetime.fromtimestamp(ts, tz=timezone.utc)
            except (TypeError, ValueError, OSError, OverflowError) as exc:
                raise MarketDataIntegrityError("Invalid Yahoo candle timestamp or value") from exc
            if (not all(isfinite(v) for v in (open_price, high_price, low_price, close_price, volume))
                    or low_price <= 0 or volume < 0 or low_price > min(open_price, close_price)
                    or high_price < max(open_price, close_price)):
                raise MarketDataIntegrityError("Invalid Yahoo candle prices or volume")

            candles.append(
                Candle(
                    symbol=symbol,
                    timestamp=timestamp,
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                    data_source=self.name,
                )
            )

        if not candles:
            raise MarketDataProviderError(f"Yahoo returned only empty bars for {symbol}.")

        self.market_states[symbol] = state
        return candles[-lookback_bars:]

    async def _fetch_payload(self, url: str, params: dict[str, str | int]) -> dict[str, object]:
        async with httpx.AsyncClient(timeout=self.timeout_seconds, headers=self.headers, follow_redirects=True) as client:
            try:
                response = await client.get(url, params=params)
                for delay in (1.25, 2.5):
                    if response.status_code != 429:
                        break
                    await asyncio.sleep(delay)
                    response = await client.get(url, params=params)
                response.raise_for_status()
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise MarketDataIntegrityError("Invalid JSON from Yahoo") from exc
                if not isinstance(payload, dict):
                    raise MarketDataIntegrityError("Invalid Yahoo response object")
                return payload
            except httpx.HTTPStatusError as exc:
                raise MarketDataProviderError(
                    f"Yahoo request failed with status {exc.response.status_code}: {exc.response.text[:200]}"
                ) from exc
            except httpx.HTTPError as exc:
                raise MarketDataProviderError(f"Yahoo request failed: {exc}") from exc

    def _interval_to_delta(self, interval: str) -> timedelta:
        if interval.endswith("m"):
            return timedelta(minutes=int(interval[:-1]))
        if interval.endswith("h"):
            return timedelta(hours=int(interval[:-1]))
        if interval.endswith("d") and interval[:-1].isdigit():
            return timedelta(days=int(interval[:-1]))
        return timedelta(days=1)

    def _history_window(self, interval: str, lookback_bars: int) -> timedelta:
        if lookback_bars <= 0:
            return timedelta(days=5)

        if interval.endswith("m") and interval[:-1].isdigit():
            interval_minutes = int(interval[:-1])
            return timedelta(days=self._intraday_calendar_days(lookback_bars, interval_minutes, max_days=7 if interval_minutes == 1 else 60))

        if interval.endswith("h") and interval[:-1].isdigit():
            interval_minutes = int(interval[:-1]) * 60
            return timedelta(days=self._intraday_calendar_days(lookback_bars, interval_minutes, max_days=180))

        if interval.endswith("d") and interval[:-1].isdigit():
            trading_days = int(interval[:-1]) * lookback_bars
            calendar_days = ceil(trading_days * (7 / 5)) + 10
            return timedelta(days=max(calendar_days, 30))

        return self._interval_to_delta(interval) * lookback_bars

    def _intraday_calendar_days(
        self,
        lookback_bars: int,
        interval_minutes: int,
        max_days: int,
    ) -> int:
        total_trading_minutes = max(1, lookback_bars * interval_minutes)
        trading_days = total_trading_minutes / 390
        calendar_days = ceil(trading_days * (7 / 5)) + 4
        return max(5, min(calendar_days, max_days))
