"""Time serial candidate evaluation on a fixed synthetic research workload."""
from argparse import ArgumentParser
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from statistics import median
from time import perf_counter

from project_invest.domain.models import Candle
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.strategy_catalog import catalog_genomes
from project_invest.services.strategy_signals import StrategySignalEngine


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--bars", type=int, default=1200)
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    if args.repeat < 1 or args.bars < 300:
        parser.error("Use at least one repetition and 300 candles.")
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(args.bars):
        close = 100 + 0.01 * index + 7 * math.sin(index / 12)
        rows.append(Candle(symbol="BENCH", timestamp=start + timedelta(minutes=15 * index),
                           open=close, high=close + 1, low=close - 1, close=close,
                           volume=100 + index % 29, data_source="mock"))
    tester = BacktestingEngine(StrategySignalEngine(), 8, 3, .05, quantity_step=.000001)
    genomes = catalog_genomes()
    durations = []
    checksum = None
    for _ in range(args.repeat):
        results = []
        begin = perf_counter()
        for genome in genomes:
            eligible = tester.development_slice(rows, genome)
            results.append(tester.run("BENCH", eligible, genome, 10000))
            results.append(tester.run_walk_forward("BENCH", eligible, genome, 10000))
        durations.append(perf_counter() - begin)
        encoded = json.dumps([r.model_dump(mode="json") for r in results], sort_keys=True)
        digest = sha256(encoded.encode()).hexdigest()
        if checksum is not None and digest != checksum:
            raise RuntimeError("Identical inputs produced different results")
        checksum = digest
    print(json.dumps({"bars": len(rows), "families": len(genomes), "runs_seconds": durations,
                      "median_seconds": median(durations), "result_sha256": checksum}))


if __name__ == "__main__":
    main()
