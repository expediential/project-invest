"""Explicit real-data 2025 study, using the same cache, ledger and executor as the API."""
import asyncio
import json
import sys

from project_invest.config import settings
from project_invest.services.equity_history import ingest_equity
from project_invest.services.experiments import ExperimentEngine, ExperimentSpec
from project_invest.services.job_queue import LocalResearchJobExecutor
from project_invest.services.market_atlas import MarketAtlas


async def main():
    atlas = MarketAtlas(settings.data_root / "atlas")
    # Separate smoke queue prevents consuming unrelated user jobs; evidence remains in the main ledger.
    from project_invest.storage.data_lake import LocalDataLake
    jobs = LocalDataLake(settings.data_root / "research_verification_jobs")
    ledger = ExperimentEngine(settings.data_root / "evidence", atlas, jobs)
    executor = LocalResearchJobExecutor(jobs, object(), market_atlas=atlas, experiments=ledger)
    refs = {}
    cached = atlas.datasets() if "--cached" in sys.argv else []
    for role, pair in (("btc", "BTC/USDT"), ("eth", "ETH/USDT")):
        if "--cached" in sys.argv:
            refs[role] = next(row["fingerprint"] for row in cached if row["instrument"]["instrument_id"] == "BINANCE:SPOT:"+pair
                              and row["bar_count"] == 8760 and row["specification"]["interval"] == "1h")
        else:
            refs[role] = (await atlas.ingest({"pair": pair, "interval": "1h", "start": "2025-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"})).split(":")[1]
        print(role, "cached", len(atlas.dataset(refs[role])["bars"]), flush=True)
    if "--cached" in sys.argv:
        refs["equity"] = next(row["fingerprint"] for row in cached if row["instrument"]["instrument_id"] == "NSE:EQUITY:RELIANCE.NS"
                               and row["specification"]["start"] == "2025-01-01" and row["specification"]["end"] == "2026-01-01")
    else:
        refs["equity"] = (await ingest_equity(atlas, {"symbol": "RELIANCE.NS", "start": "2025-01-01", "end": "2026-01-01"})).split(":")[1]
    equity = atlas.dataset(refs["equity"])
    print("equity", len(equity["bars"]), "missing sessions", equity["missing_sessions"], flush=True)
    for kind in ("buy_hold", "trend", "volatility", "cross_market"):
        spec = ExperimentSpec(kind=kind, hypothesis="Overnight crypto conditions and later NSE absolute opening gaps" if kind == "cross_market" else "Prespecified " + kind + " versus buy-and-hold after costs",
            datasets=refs if kind == "cross_market" else {"asset": refs["equity"]},
            start="2025-01-01T00:00:00Z", train_end="2025-07-01T00:00:00Z", validation_end="2025-10-01T00:00:00Z", end="2026-01-01T00:00:00Z")
        attempt = ledger.submit(spec)
        job = jobs.claim_next_job(executor.worker_id)
        if job:
            await executor._execute(job)
        result = ledger.get(attempt["attempt_id"])
        report = result.get("result") or {}
        print(json.dumps({"kind": kind, "attempt_id": result["attempt_id"], "status": result["status"],
            "failure": result["failure_reason"], "conclusion": report.get("conclusion"), "samples": report.get("sample_sizes"),
            "runtime_seconds": result.get("runtime_seconds"), "result_checksum": result["result_checksum"]}), flush=True)
        if result["status"] == "succeeded":
            repeat = ledger.submit(spec, reproduce=True)
            await executor._execute(jobs.claim_next_job(executor.worker_id))
            print("reproduced", repeat["attempt_id"], ledger.get(repeat["attempt_id"])["reproduced_checksum_match"], flush=True)


if __name__ == "__main__":
    asyncio.run(main())
