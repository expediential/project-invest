"""Warm the crypto research cache without writing a portfolio or research report."""
import argparse
import asyncio
from pathlib import Path

from project_invest.providers.base import MarketDataProviderError
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.providers.spot_history import YEAR_BARS


async def backfill(root):
    provider = BinanceSpotProvider(history_root=root / "binance-history")
    failures = []
    for symbol in ("BTC/USDT", "ETH/USDT", "SOL/USDT"):
        try:
            bars = await provider.fetch_candles(symbol, "15m", YEAR_BARS)
        except MarketDataProviderError as exc:
            failures.append(symbol)
            print(f"{symbol} incomplete | {exc}", flush=True)
        else:
            print(f"{symbol} | {len(bars)} verified 15m bars | {bars[0].timestamp} through {bars[-1].timestamp}"
                  f" | latest candle cross-checked: {bool(bars[-1].witness)}", flush=True)
    if failures:
        raise SystemExit("Rerun to resume incomplete downloads for " + ", ".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1] / "runtime/crypto_paper")
    asyncio.run(backfill(parser.parse_args().root))
