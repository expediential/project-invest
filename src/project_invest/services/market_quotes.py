"""Bounded, read-only quote polling; quotes never enter the fill ledger or backtests."""
import asyncio
from contextlib import suppress
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from project_invest.domain.models import utc_now


class MarketQuote(BaseModel):
    symbol: str
    price: float = Field(gt=0, allow_inf_nan=False)
    currency: str
    source: str
    observed_at: datetime
    received_at: datetime = Field(default_factory=utc_now)
    market_state: Literal["open", "closed", "unknown"] = "unknown"
    note: str

    @field_validator("observed_at", "received_at")
    @classmethod
    def aware_time(cls, value):
        if value.utcoffset() is None:
            raise ValueError("Quote timestamps must include a timezone")
        return value


class MarketQuoteFeed:
    def __init__(self, provider, symbols, refresh_seconds=10, max_symbols=12):
        self.provider = provider
        self.symbols = list(dict.fromkeys(symbols))[:max_symbols]
        self.omitted_symbols = max(0, len(set(symbols)) - len(self.symbols))
        self.refresh_seconds = refresh_seconds
        self.quotes = {}
        self.errors = {}
        self.last_attempt_at = None
        self._task = None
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

    async def _run(self):
        while True:
            await self.refresh()
            await asyncio.sleep(self.refresh_seconds)

    async def refresh(self):
        if self._refresh_lock.locked():
            return
        async with self._refresh_lock:
            self.last_attempt_at = utc_now()
            semaphore = asyncio.Semaphore(4)

            async def fetch(symbol):
                async with semaphore:
                    try:
                        method = getattr(self.provider, "fetch_quote", None)
                        if method is None:
                            raise ValueError("This provider does not supply live quotes (mock data is not a live feed).")
                        quote = await asyncio.wait_for(method(symbol), timeout=12)
                        if quote.symbol != symbol:
                            raise ValueError("Provider returned a different instrument")
                        age = (utc_now() - quote.observed_at).total_seconds()
                        if age < -5:
                            raise ValueError("Provider quote timestamp is in the future")
                        previous = self.quotes.get(symbol)
                        if previous and quote.observed_at < previous.observed_at:
                            raise ValueError("Provider quote timestamp moved backwards")
                        self.quotes[symbol] = quote
                        self.errors.pop(symbol, None)
                    except Exception as exc:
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
                         "error": error})
        return {"quotes": rows, "refresh_seconds": self.refresh_seconds,
                "last_attempt_at": self.last_attempt_at, "as_of": now,
                "omitted_symbols": self.omitted_symbols,
                "note": "Provider quotes polled independently of completed-candle paper decisions. Not an exchange tick-for-tick feed."}
