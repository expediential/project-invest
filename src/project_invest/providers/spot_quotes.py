"""Bounded hedged reads for display quotes on the exact spot pair."""

import asyncio
from datetime import datetime, timezone
import re

import httpx

from project_invest.domain.models import utc_now
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.market_quotes import MarketQuote


class PublicSpotQuotes:
    def __init__(self, primary, client: httpx.AsyncClient, hedge_seconds=0.75):
        self.primary = primary
        self.client = client
        self.hedge_seconds = hedge_seconds

    def stream_quotes(self, symbols):
        return self.primary.stream_quotes(symbols)

    async def _okx(self, symbol):
        pair = symbol.replace("/", "-")
        response = await self.client.get(
            "https://www.okx.com/api/v5/market/trades",
            params={"instId": pair, "limit": 1},
        )
        response.raise_for_status()
        payload = response.json()
        row = payload["data"][0]
        if payload["code"] != "0" or row["instId"] != pair:
            raise ValueError("Unexpected OKX instrument")
        return MarketQuote(
            symbol=symbol,
            currency=symbol.split("/")[1],
            source="OKX spot",
            price=row["px"],
            observed_at=datetime.fromtimestamp(int(row["ts"]) / 1000, timezone.utc),
            market_state="open",
            note="Public spot trade",
        )

    async def _coinbase(self, symbol):
        response = await self.client.get(
            f"https://api.exchange.coinbase.com/products/{symbol.replace('/', '-')}/ticker"
        )
        response.raise_for_status()
        row = response.json()
        return MarketQuote(
            symbol=symbol,
            currency=symbol.split("/")[1],
            source="Coinbase Exchange",
            price=row["price"],
            observed_at=row["time"],
            market_state="open",
            note="Latest trade on the requested spot product",
        )

    async def _gate(self, symbol):
        pair = symbol.replace("/", "_")
        response = await self.client.get(
            "https://api.gateio.ws/api/v4/spot/trades",
            params={"currency_pair": pair, "limit": 1},
        )
        response.raise_for_status()
        trade = response.json()[0]
        if trade["currency_pair"] != pair:
            raise ValueError("Unexpected Gate spot pair")
        return MarketQuote(
            symbol=symbol,
            currency=symbol.split("/")[1],
            source="Gate spot",
            price=trade["price"],
            observed_at=datetime.fromtimestamp(
                float(trade["create_time_ms"]) / 1000, timezone.utc
            ),
            market_state="open",
            note="Public spot trade",
        )

    async def fetch_quote(self, symbol):
        if not re.fullmatch(r"[A-Z0-9]{1,16}/[A-Z0-9]{1,16}", symbol):
            raise ValueError("Expected BASE/QUOTE")

        def start(fetch):
            return asyncio.create_task(asyncio.wait_for(fetch(symbol), timeout=8))

        tasks = [start(self.primary.fetch_quote)]
        pending = set(tasks)
        delayed = None
        ahead_by = []
        try:
            while pending:
                primary_only = len(tasks) == 1
                done, pending = await asyncio.wait(
                    pending,
                    timeout=self.hedge_seconds if primary_only else None,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in tasks:
                    if task not in done:
                        continue
                    try:
                        quote = task.result()
                        age = (utc_now() - quote.observed_at).total_seconds()
                        if (
                            quote.symbol != symbol
                            or quote.currency != symbol.split("/")[1]
                        ):
                            continue
                        if age < -5:
                            ahead_by.append(-age)
                            continue
                        if age <= 120:
                            return quote
                        if delayed is None or quote.observed_at > delayed.observed_at:
                            delayed = quote
                    except (
                        httpx.HTTPError,
                        MarketDataProviderError,
                        ValueError,
                        KeyError,
                        IndexError,
                        TypeError,
                        OverflowError,
                        OSError,
                    ):
                        continue
                if primary_only:
                    backups = [
                        start(fetch)
                        for fetch in (self._okx, self._coinbase, self._gate)
                    ]
                    tasks.extend(backups)
                    pending.update(backups)
            if delayed is not None:
                return delayed
            if ahead_by:
                raise MarketDataProviderError(
                    f"No usable spot quote. A market timestamp is {min(ahead_by):.0f}s ahead of this host. "
                    "Check the host clock and time synchronization.")
            raise MarketDataProviderError(
                "No valid spot quote from Binance, OKX, Coinbase Exchange or Gate"
            )
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
