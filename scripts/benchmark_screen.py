"""Benchmark the training screen on explicitly synthetic bars, without starting a worker."""
from datetime import datetime, timedelta, timezone
from math import sin
from statistics import median
from time import perf_counter

from project_invest.domain.models import Candle
from project_invest.services.compute import cuda_info, screen_candidates
from project_invest.services.strategy_catalog import catalog_genomes


def workload():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(4800):
        price = 100 + i * .01 + 4 * sin(i / 13)
        rows.append(Candle(symbol="BENCH", timestamp=start + timedelta(minutes=15*i),
                           open=price, high=price+1, low=price-.8, close=price+.2,
                           volume=100+i%17, data_source="mock"))
    genomes = [g for page in range(40) for g in catalog_genomes(page)]
    return rows, genomes


if __name__ == "__main__":
    print(cuda_info()["device"])
    rows, genomes = workload()
    durations = []
    for repetition in range(6):
        begin = perf_counter()
        scores = screen_candidates(rows, genomes, 3, 8)
        elapsed = perf_counter() - begin  # Results have reached host memory.
        if repetition:
            durations.append(elapsed)
    print(f"{len(scores)} candidates x {len(rows)} bars | median {median(durations):.6f}s | "
          f"score sum {sum(scores):.12f}")
