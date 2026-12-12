"""Bounded, read-only quote polling; quotes never enter the fill ledger or backtests."""
import asyncio
from collections import deque
from contextlib import aclosing, suppress
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from project_invest.domain.models import utc_now


class MarketQuote(BaseModel):
    symbol: str
    price: float = Field(gt=0, allow_inf_nan=False)
    currency: str
    source: str
    observed_at: AwareDatetime
    received_at: AwareDatetime = Field(default_factory=utc_now)
    market_state: Literal["open", "closed", "unknown"] = "unknown"
    note: str
    transport: Literal["poll", "stream"] = "poll"

    aggregate_trade_id: int | None = Field(default=None, ge=0, strict=True)


class MarketQuoteFeed:
    def __init__(self, provider, symbols, refresh_seconds=10, max_symbols=12):
        self.provider = provider
        unique_symbols = list(dict.fromkeys(symbols))
        self.symbols = unique_symbols[:max_symbols]
        self.omitted_symbols = len(unique_symbols) - len(self.symbols)
        self.refresh_seconds = refresh_seconds
        self.quotes = {}
        self.errors = {}
        self.last_attempt_at = None
        self._task = None
        self._stream_task = None
        self.stream_status = "connecting" if hasattr(provider, "stream_quotes") else None
        # Five minutes can intersect 301 distinct provider seconds at the boundaries.
        self.history = {symbol: deque(maxlen=301) for symbol in self.symbols}
        self._refresh_lock = asyncio.Lock()

    async def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._stream_task:
            self._stream_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._stream_task
            self._stream_task = None

    async def _run(self):
        while True:
            await self.refresh()
            if self._stream_task is None and self.symbols and hasattr(self.provider, "stream_quotes"):
                self._stream_task = asyncio.create_task(self._stream())
            await asyncio.sleep(self.refresh_seconds)

    async def _stream(self):
        delay = 1
        while True:
            try:
                async with aclosing(self.provider.stream_quotes(self.symbols)) as quotes:
                    async for quote in quotes:
                        self._record(quote.symbol, quote, ignore_older=True)
                        self.stream_status = "receiving"
                        delay = 1
            except Exception as exc:
                self.stream_status = f"Reconnecting ({type(exc).__name__}); polling available"
            else:
                self.stream_status = "Reconnecting; polling available"
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    def _record(self, symbol, quote, *, ignore_older=False):
        if symbol not in self.history or quote.symbol != symbol:
            raise ValueError("Provider returned a different instrument")
        if (quote.observed_at - utc_now()).total_seconds() > 5:
            raise ValueError("Provider quote timestamp is in the future")
        previous = self.quotes.get(symbol)
        if previous:
            older = quote.observed_at < previous.observed_at
            if previous.source == quote.source and previous.aggregate_trade_id is not None and quote.aggregate_trade_id is not None:
                if previous.aggregate_trade_id == quote.aggregate_trade_id and (
                    previous.price != quote.price or previous.observed_at != quote.observed_at
                ):
                    raise ValueError("Conflicting observations for the same aggregate trade")
                if ignore_older and quote.transport == "poll" and quote.aggregate_trade_id == previous.aggregate_trade_id:
                    return
                older = older or quote.aggregate_trade_id < previous.aggregate_trade_id
            elif ignore_older and quote.transport == "poll" and quote.observed_at == previous.observed_at:
                # A concurrent quote arrived first. There is no exchange ID to order this tie.
                return
            if older:
                if ignore_older:
                    return
                raise ValueError("Provider quote time or trade ID moved backwards")
        self.quotes[symbol] = quote
        self.errors.pop(symbol, None)
        points = self.history[symbol]
        if previous and (previous.source != quote.source or previous.currency != quote.currency):
            points.clear()
        point = (int(quote.observed_at.timestamp() * 1000), quote.price)
        if points and points[-1][0] // 1000 == point[0] // 1000:
            points[-1] = point
        else:
            points.append(point)

    async def refresh(self):
        if self._refresh_lock.locked():
            return
        async with self._refresh_lock:
            self.last_attempt_at = utc_now()
            semaphore = asyncio.Semaphore(4)

            async def fetch(symbol):
                async with semaphore:
                    initial = self.quotes.get(symbol)
                    if initial and initial.transport == "stream" and self.stream_status == "receiving":
                        now = utc_now()
                        if (now - min(initial.received_at, initial.observed_at)).total_seconds() < self.refresh_seconds:
                            return
                    try:
                        method = getattr(self.provider, "fetch_quote", None)
                        if method is None:
                            raise ValueError("This provider does not supply live quotes (mock data is not a live feed).")
                        quote = await asyncio.wait_for(method(symbol), timeout=12)
                        latest = self.quotes.get(symbol)
                        self._record(symbol, quote, ignore_older=latest is not initial)
                    except Exception as exc:
                        if self.quotes.get(symbol) is initial:
                            self.errors[symbol] = f"{type(exc).__name__}: {str(exc)[:180]}"

            await asyncio.gather(*(fetch(symbol) for symbol in self.symbols))

    def snapshot(self):
        now = utc_now()
        rows = []
        for symbol in self.symbols:
            quote = self.quotes.get(symbol)
            error = self.errors.get(symbol)
            age = max(0, (now - quote.observed_at).total_seconds()) if quote else None
            receipt_age = max(0, (now - quote.received_at).total_seconds()) if quote else None
            state = "unavailable"
            if quote:
                state = "closed" if quote.market_state == "closed" else "fresh" if age <= 120 else "delayed"
                if error or receipt_age > max(30, self.refresh_seconds * 3):
                    state = "disconnected"
            rows.append({**(quote.model_dump(mode="json") if quote else {"symbol": symbol, "price": None}),
                         "state": state, "age_seconds": round(age, 1) if age is not None else None,
                         "history": list(self.history[symbol]), "error": error})
        return {"quotes": rows, "refresh_seconds": self.refresh_seconds,
                "last_attempt_at": self.last_attempt_at, "stream_status": self.stream_status, "as_of": now,
                "omitted_symbols": self.omitted_symbols,
                "note": "Charts sample provider timestamps. Paper decisions use completed candles."}
