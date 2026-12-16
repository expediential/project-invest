"""Forecast each configured spot pair independently of browser traffic."""
import asyncio
import logging

from project_invest.domain.clock import utc_now
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.target_frequency import BAR, target_frequency

LOG = logging.getLogger(__name__)
PAIRS = ("BTC/USDT", "ETH/USDT", "SOL/USDT")


def _estimates(bars, quote):
    price = quote.price
    distance = (10, 20, 50)[int(quote.observed_at.timestamp()) // 300 % 3]
    return [target_frequency(bars, quote.symbol, price, round(price * (1 + bps / 10000), 8),
                             5, quote.observed_at, require_week=True, mode="touch" if bps else "close")
            for bps in (-distance, 0, distance)]


class AutomaticTargets:
    def __init__(self, history, memory, symbols):
        self.history = history
        self.memory = memory
        self.symbols = [s for s in PAIRS if s in symbols]
        self.waiting = set()

    async def forecast(self, symbol):
        bars = await self.history.candles(symbol)
        provider = self.history.provider
        quote = await provider.fetch_quote(symbol)
        if (quote.symbol != symbol or quote.market_state != "open" or quote.currency != "USDT"
                or quote.source != "binance_public_spot" or not bars
                or not bars[-1].timestamp + BAR <= quote.observed_at < bars[-1].timestamp + 2 * BAR):
            raise MarketDataProviderError("Waiting for a current Binance trade and matching history.")
        results = await asyncio.to_thread(_estimates, bars, quote)
        offset = await provider.verified_market_time() - utc_now().timestamp()
        return await asyncio.to_thread(self.memory.record_batch, results, offset)

    async def run_pair(self, symbol):
        while True:
            try:
                deadline = await asyncio.to_thread(self.memory.latest, symbol)
                # Prepare the next set just before expiry so starts can be contiguous.
                delay = deadline - utc_now().timestamp() - 5
                if delay > 0:
                    await asyncio.sleep(min(delay, 300))
                batch = await asyncio.wait_for(self.forecast(symbol), timeout=35)
                self.waiting.discard(symbol)
                if not batch:
                    await asyncio.sleep(3)
            except Exception:
                self.waiting.add(symbol)
                LOG.warning("Automatic targets deferred for %s", symbol, exc_info=True)
                await asyncio.sleep(20)

    async def run(self):
        await asyncio.gather(*(self.run_pair(s) for s in self.symbols))

    async def snapshot(self):
        rows = await asyncio.to_thread(self.memory.summary, self.symbols)
        for row in rows:
            row["waiting"] = row["symbol"] in self.waiting
        return {"pairs": rows, "as_of": utc_now()}
