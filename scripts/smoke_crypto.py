r"""Explicit public-network smoke check; saves real completed history in Market Atlas.

Run with .venv\Scripts\python scripts/smoke_crypto.py (not part of offline CI).
"""
import asyncio
from datetime import datetime, timedelta, timezone

from project_invest.config import settings
from project_invest.services.market_atlas import MarketAtlas


async def main():
    atlas = MarketAtlas(settings.data_root / "atlas")
    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    for pair in ("BTC/USDT", "ETH/USDT", "SOL/USDT"):
        reference = await atlas.ingest({"pair": pair, "interval": "1h", "start": end - timedelta(days=1), "end": end})
        manifest = atlas.dataset(reference.split(":")[1])
        print(f'{pair}: {len(manifest["bars"])} bars, {len(manifest["missing_open_times"])} gaps, {reference}')


if __name__ == "__main__":
    asyncio.run(main())
