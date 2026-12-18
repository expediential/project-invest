"""Read-only spot history from Binance's public market-data-only host."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import monotonic

import httpx
from websockets.asyncio.client import connect

from project_invest.domain.clock import utc_now
from project_invest.domain.candle_witness import CHILD_INTERVALS, reconcile_binance_candle
from project_invest.domain.instruments import HistoricalBar, Instrument, RESOLUTIONS
from project_invest.providers.base import MarketDataIntegrityError, MarketDataProviderError
from project_invest.providers.spot_history import BLOCK, research_history
from project_invest.domain.models import Candle
from project_invest.services.market_quotes import MarketQuote


class BinanceSpotProvider:
    name = "binance_public_spot"
    base_url = "https://data-api.binance.vision"
    # Native resolutions used by the automatic crypto paper profile.
    witness_intervals = CHILD_INTERVALS
    instrument_ttl_seconds = 300

    def __init__(self, transport=None, sleep=asyncio.sleep, *, history_root=None):
        self.history_root = history_root
        self.transport = transport
        self.sleep = sleep
        self._instruments = {}
        self._instrument_expiry = {}
        self._instrument_locks = {}
        self._clock_sample = None
        self._clock_lock = asyncio.Lock()

    async def verified_market_time(self):
        async with self._clock_lock:
            if self._clock_sample is None or monotonic() - self._clock_sample[1] >= 60:
                async with httpx.AsyncClient(base_url=self.base_url, timeout=5, transport=self.transport) as client:
                    payload, sent, received = await self._get(client, "/api/v3/time", {}, timed=True)
                stamp = payload.get("serverTime") if isinstance(payload, dict) else None
                if type(stamp) is not int or stamp <= 0 or received - sent > 5:
                    raise MarketDataIntegrityError("Could not verify the Binance market clock. Retry on the next cycle.")
                self._clock_sample = (stamp / 1000, (sent + received) / 2)
        server, sampled = self._clock_sample
        market_now = server + monotonic() - sampled
        offset = market_now - utc_now().timestamp()
        if abs(offset) > 5:
            raise MarketDataIntegrityError(
                f"Binance and host clocks differ by {abs(offset):.0f}s. Sync the host clock before paper trading.")
        return market_now

    async def fetch_candles(self, symbol: str, interval: str, lookback_bars: int) -> list[Candle]:
        instrument = await self._verified_instrument(symbol)
        if instrument.status != "TRADING":
            raise MarketDataProviderError("Spot pair is not trading")
        step = RESOLUTIONS[interval]
        end = datetime.fromtimestamp(int(await self.verified_market_time()) // step * step, timezone.utc)
        start = end - timedelta(seconds=step * lookback_bars)
        if self.history_root is not None and interval == "15m" and lookback_bars > BLOCK:
            rows = await research_history(self, self.history_root, instrument, start, end)
        else:
            rows = await self.history(instrument, interval, start, end)
        candles = [Candle(symbol=symbol, timestamp=row.open_time, open=row.open, high=row.high,
            low=row.low, close=row.close, volume=row.volume, data_source=self.name) for row in rows[-lookback_bars:]]
        child_interval = self.witness_intervals.get(interval)
        if child_interval:
            if not rows or any(a.available_at != b.open_time for a, b in zip(rows, rows[1:])):
                raise MarketDataIntegrityError(f"{symbol} {interval}: missing history in the requested market series")
            parent = rows[-1]
            if parent.available_at != end:
                raise MarketDataIntegrityError(f"{symbol} {interval}: latest completed candle missing")
            try:
                children = await self.history(instrument, child_interval, parent.open_time, parent.available_at)
            except MarketDataProviderError as exc:
                raise MarketDataIntegrityError(f"{symbol} {interval}: {child_interval} cross-check unavailable: {exc}") from exc
            try:
                candles[-1].witness = reconcile_binance_candle(symbol, interval, parent, children)
            except (ValueError, OverflowError) as exc:
                raise MarketDataIntegrityError(str(exc)) from exc
        return candles

    async def _verified_instrument(self, symbol: str) -> Instrument:
        if self._instrument_expiry.get(symbol, 0) <= monotonic():
            lock = self._instrument_locks.setdefault(symbol, asyncio.Lock())
            async with lock:
                if self._instrument_expiry.get(symbol, 0) <= monotonic():
                    self._instruments[symbol] = await self.instrument(symbol)
                    self._instrument_expiry[symbol] = monotonic() + self.instrument_ttl_seconds
        return self._instruments[symbol]

    async def fetch_quote(self, symbol: str) -> MarketQuote:
        instrument = await self._verified_instrument(symbol)
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10, transport=self.transport) as client:
            rows = await self._get(client, "/api/v3/aggTrades", {"symbol": instrument.native_symbol, "limit": 1})
        if not isinstance(rows, list) or not rows:
            raise MarketDataProviderError("No recent public spot trades returned")
        return MarketQuote(symbol=symbol, price=rows[-1]["p"], aggregate_trade_id=rows[-1]["a"], currency=instrument.quote_currency,
            source=self.name, observed_at=datetime.fromtimestamp(int(rows[-1]["T"])/1000, timezone.utc),
            market_state="open" if instrument.status == "TRADING" else "closed",
            note="Latest public Binance spot trade; polling can miss intermediate ticks.")

    async def stream_quotes(self, symbols):
        # A faster display venue may cancel the initial Binance poll before it
        # verifies the instrument. Bootstrap the stream independently.
        slots = asyncio.Semaphore(4)

        async def verify(symbol):
            async with slots:
                try:
                    return await asyncio.wait_for(self._verified_instrument(symbol), timeout=8)
                except (MarketDataProviderError, httpx.HTTPError, TimeoutError):
                    return

        verified = await asyncio.gather(*(verify(symbol) for symbol in symbols))
        pairs = {instrument.native_symbol: symbol for symbol, instrument in zip(symbols, verified, strict=True)
                 if instrument is not None and instrument.status == "TRADING"}
        if not pairs:
            raise MarketDataProviderError("Waiting for verified spot instruments")
        streams = "/".join(native.lower() + "@aggTrade" for native in pairs)
        waiting = set(symbols) - set(pairs.values())
        recheck_at = min(self._instrument_expiry[s] for s in pairs.values())
        async with connect("wss://data-stream.binance.vision/stream?streams=" + streams,
                           open_timeout=10, close_timeout=2, max_size=65536) as socket:
            while True:
                packet = json.loads(await asyncio.wait_for(socket.recv(), timeout=60))
                now = monotonic()
                if now >= recheck_at or any(self._instrument_expiry.get(s, 0) > now
                                            and self._instruments[s].status == "TRADING" for s in waiting):
                    return  # Rebuild subscriptions from current exchange metadata.
                trade = packet["data"]
                native = trade["s"]
                if (native not in pairs or trade["e"] != "aggTrade"
                        or packet["stream"] != native.lower() + "@aggTrade"):
                    raise MarketDataProviderError("Unexpected spot trade stream")
                symbol = pairs[native]
                yield MarketQuote(symbol=symbol, price=trade["p"], aggregate_trade_id=trade["a"], source=self.name,
                    currency=self._instruments[symbol].quote_currency, market_state="open",
                    observed_at=datetime.fromtimestamp(trade["T"]/1000, timezone.utc),
                    transport="stream", note="Binance public spot aggregate trade")

    async def _get(self, client, path, params, *, timed=False):
        endpoint = path
        alternate = "https://api.binance.com" + path
        for attempt in range(3):
            delay = 2 ** attempt
            try:
                # A clock sample measures just the successful request. Including
                # an earlier timeout or backoff would shift its midpoint.
                sent = monotonic()
                response = await client.get(endpoint, params=params)
                received = monotonic()
                if response.status_code not in {429, 500, 502, 503, 504}:
                    response.raise_for_status()
                    try:
                        data = response.json()
                        return (data, sent, received) if timed else data
                    except ValueError as exc:
                        raise MarketDataIntegrityError("Invalid JSON from the spot data provider") from exc
                try:
                    delay = max(delay, float(response.headers.get("Retry-After", "0")))
                except ValueError:
                    pass
                if delay > 30:
                    raise MarketDataProviderError("Provider rate limit requires a later manual retry")
                if response.status_code >= 500:
                    endpoint = alternate if endpoint == path else path
            except httpx.HTTPStatusError as exc:
                raise MarketDataProviderError(f"Permanent public-provider error: HTTP {exc.response.status_code}") from exc
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                endpoint = alternate if endpoint == path else path
            if attempt < 2:
                await self.sleep(delay)
        raise MarketDataProviderError("Public provider unavailable after three attempts")

    async def instrument(self, pair: str) -> Instrument:
        base, quote = pair.split("/")
        async with httpx.AsyncClient(base_url=self.base_url, timeout=15, transport=self.transport) as client:
            data = await self._get(client, "/api/v3/exchangeInfo", {"symbol": base + quote})
        symbols = data.get("symbols", [])
        if not symbols:
            raise MarketDataProviderError("Spot instrument not found")
        entry = symbols[0]
        if (entry["symbol"] != base + quote or entry["baseAsset"] != base or entry["quoteAsset"] != quote
                or not entry.get("isSpotTradingAllowed", False)):
            raise MarketDataProviderError("Provider symbol is not the requested spot instrument")
        filters = {item["filterType"]: item for item in entry["filters"]}
        return Instrument(instrument_id=f"BINANCE:SPOT:{pair}", asset_class="crypto_spot", venue="BINANCE",
                          native_symbol=entry["symbol"], base_currency=base, quote_currency=quote,
                          calendar="24/7", timezone="UTC", provider=self.name, status=entry["status"],
                          price_tick=Decimal(filters["PRICE_FILTER"]["tickSize"]),
                          quantity_step=Decimal(filters["LOT_SIZE"]["stepSize"]),
                          minimum_quantity=Decimal(filters["LOT_SIZE"]["minQty"]),
                          minimum_notional=Decimal(filters.get("NOTIONAL", filters.get("MIN_NOTIONAL", {})).get("minNotional", "0")))

    async def target_extremes(self, symbol, start, end):
        """Only traded prices in the exact half-open interval can settle a target."""
        instrument = await self._verified_instrument(symbol)
        now = datetime.fromtimestamp(await self.verified_market_time(), timezone.utc)
        if start.microsecond or end.microsecond or end <= start or end > now:
            raise MarketDataProviderError("Waiting for the complete target window.")
        # Whole-minute boundaries need no partial candles. Off-grid checks
        # still use every second so no pre-window trades are included.
        aligned = start.second == end.second == 0
        step = timedelta(seconds=60 if aligned else 1)
        bars = await self.history(instrument, "1m" if aligned else "1s", start, end, now=now)
        cursor = start
        for bar in bars:
            if bar.open_time != cursor or bar.available_at != cursor + step:
                raise MarketDataIntegrityError("Gap in target window.")
            cursor = bar.available_at
        trades = [bar for bar in bars if bar.volume > 0]
        if cursor != end or not trades:
            raise MarketDataIntegrityError("Incomplete target window or no recorded trades.")
        return min(bar.low for bar in trades), max(bar.high for bar in trades), trades[-1].close

    async def history(self, instrument: Instrument, interval: str, start: datetime, end: datetime,
                      now: datetime | None = None) -> list[HistoricalBar]:
        # One-second candles are for settlement only, outside the research resolutions.
        step = 1000 if interval == "1s" else RESOLUTIONS[interval] * 1000
        cursor, stop = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
        cutoff = int((now or utc_now()).timestamp() * 1000)
        bars = {}
        async with httpx.AsyncClient(base_url=self.base_url, timeout=15, transport=self.transport) as client:
            while cursor < min(stop, cutoff):
                rows = await self._get(client, "/api/v3/klines", {
                    "symbol": instrument.native_symbol, "interval": interval,
                    "startTime": cursor, "endTime": stop - 1, "limit": 1000})
                if not isinstance(rows, list):
                    raise MarketDataProviderError("Invalid kline response")
                if not rows:
                    break
                if any(not isinstance(row, list) or len(row) < 7 or type(row[0]) is not int or type(row[6]) is not int for row in rows):
                    raise MarketDataIntegrityError("Invalid kline row or timestamps")
                next_cursor = max(row[0] for row in rows) + step
                if next_cursor <= cursor:
                    raise MarketDataProviderError("Provider pagination did not advance")
                for row in rows:
                    opened = int(row[0])
                    closed = opened + step
                    if opened < cursor or opened >= stop or closed > min(stop, cutoff):
                        continue
                    if opened % step or int(row[6]) != closed - 1:
                        raise MarketDataProviderError("Unexpected candle timestamp alignment")
                    try:
                        bar = HistoricalBar(open_time=datetime.fromtimestamp(opened / 1000, timezone.utc),
                                            available_at=datetime.fromtimestamp(closed / 1000, timezone.utc),
                                            open=row[1], high=row[2], low=row[3], close=row[4], volume=row[5])
                    except ValueError as exc:
                        raise MarketDataIntegrityError("Invalid OHLCV in spot candle") from exc
                    if opened in bars and bars[opened] != bar:
                        raise MarketDataProviderError("Conflicting duplicate candle")
                    bars[opened] = bar
                cursor = next_cursor
                if cursor < min(stop, cutoff):
                    await self.sleep(0.15)
        return [bars[key] for key in sorted(bars)]
