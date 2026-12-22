"""One bounded crypto experiment over existing evidence. No network or order adapter."""
from argparse import ArgumentParser
from datetime import timedelta
from hashlib import sha256
import json
import math
from pathlib import Path

from pydantic import TypeAdapter

from project_invest.config import Settings
from project_invest.domain.models import Candle, ResearchCycleReport, RiskLimits, StrategyFamily
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.multi_timeframe import MultiTimeframeGate
from project_invest.services.risk import RiskManager
from project_invest.services.strategy_catalog import CATALOG_ROUNDS, catalog_genomes
from project_invest.services.strategy_evolution import matched_risk_target
from project_invest.services.strategy_promotion import without_largest_win
from project_invest.services.strategy_signals import StrategySignalEngine


def window(rows, symbol, end, count):
    selected = [row for row in rows if row.timestamp <= end][-count:]
    if len(selected) != count or selected[-1].timestamp != end:
        raise ValueError("Incomplete research window")
    for i, row in enumerate(selected):
        if (row.data_source != "binance_public_spot" or row.symbol != symbol
                or not all(map(math.isfinite, [row.open, row.high, row.low, row.close, row.volume]))
                or not 0 < row.low <= min(row.open, row.close) <= max(row.open, row.close) <= row.high
                or row.volume < 0
                or (i and row.timestamp - selected[i-1].timestamp != timedelta(minutes=15))):
            raise ValueError("Rejected invalid, foreign or discontinuous bars")
    return selected


def trials(page, start, end, compare_volume, compare_target=False):
    if compare_volume and compare_target:
        raise ValueError("Change one parameter at a time.")
    for index, genome in enumerate(catalog_genomes(page)[start:end], start):
        if compare_target:
            paired = matched_risk_target(genome)
            if paired:
                yield index, genome
                yield index, paired
        elif not compare_volume:
            yield index, genome
        elif genome.family == StrategyFamily.BREAKOUT:
            # The library halves the stored parameter and floors the ratio at 0.70.
            yield index, genome
            yield index, genome.model_copy(update={
                "strategy_id": genome.strategy_id + "-volume-100", "volume_confirmation": 2.0,
            })


def run(root, symbol, page, start, end, *, compare_volume=False, compare_target=False):
    candidates = list(trials(page, start, end, compare_volume, compare_target))
    if not candidates:
        raise ValueError("No matching trials in the selected catalog slice.")
    report = ResearchCycleReport.model_validate_json((root/"reports/latest-research.json").read_bytes())
    if (not report.report_id or report.provider != "binance_public_spot" or report.interval != "15m"
            or symbol not in report.catalog_observations or symbol in report.symbol_data_errors):
        raise ValueError("A completed Binance 15-minute research report is required")
    cutoff = max(o.last_input_candle for o in report.catalog_observations[symbol].values())
    if cutoff + timedelta(minutes=15) > report.finished_at:
        raise ValueError("Research included an incomplete candle")
    path = root / "processed" / (symbol.replace("/", "_") + "-15m.json")
    rows = window(TypeAdapter(list[Candle]).validate_json(path.read_bytes()), symbol, cutoff, 35040)
    settings = Settings()
    limits = RiskLimits(**{k: getattr(settings, k) for k in RiskLimits.model_fields})
    gate = MultiTimeframeGate(["1h"], settings.confirmation_short_window,
                              settings.confirmation_long_window, settings.confirmation_min_trend_strength)
    bt = BacktestingEngine(StrategySignalEngine(), settings.order_slippage_bps, settings.fee_bps,
                           limits.max_risk_per_trade, quantity_step=.000001, periods_per_year=35040,
                           close_only_exits=True, hourly_gate=gate, risk_manager=RiskManager(limits,.000001))
    for index, genome in candidates:
        development = bt.development_slice(rows, genome)
        digest = sha256(TypeAdapter(list[Candle]).dump_json(development)).hexdigest()
        result = bt.run_walk_forward(symbol, rows, genome, 10000)
        yield dict(report=str(report.report_id), symbol=symbol, page=page, index=index,
                   minimum_volume_ratio=(max(.7, genome.volume_confirmation * .5)
                                         if genome.family == StrategyFamily.BREAKOUT else None),
                   development_sha256=digest, last_development=development[-1].timestamp.isoformat(),
                   genome=genome.model_dump(mode="json"), fees_bps=settings.fee_bps,
                   slippage_bps=settings.order_slippage_bps, risk=limits.model_dump(), capital=10000,
                   validation=result.model_dump(mode="json"), net_without_best=without_largest_win(result),
                   holdout_evaluated=False)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("runtime/crypto_paper"))
    parser.add_argument("--symbol", choices=["SOL/USDT", "BTC/USDT", "ETH/USDT"], required=True)
    parser.add_argument("--page", type=int, default=0, choices=range(CATALOG_ROUNDS))
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--end", type=int, default=len(catalog_genomes()))
    comparisons = parser.add_mutually_exclusive_group()
    comparisons.add_argument("--compare-risk-target", action="store_true",
                             help="Compare catalog controls with a profit target equal to the stop distance.")
    comparisons.add_argument("--compare-breakout-volume", action="store_true",
                        help="Replay just the catalog breakout at its original and 1.00x volume floors.")
    args = parser.parse_args()
    if not 0 <= args.start < args.end <= len(catalog_genomes()):
        parser.error("Use a nonempty slice within a single catalog page")
    for row in run(args.data, args.symbol, args.page, args.start, args.end,
                   compare_volume=args.compare_breakout_volume, compare_target=args.compare_risk_target):
        print(json.dumps(row, allow_nan=False), flush=True)
