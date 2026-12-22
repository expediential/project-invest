from __future__ import annotations

import random
import multiprocessing
from copy import copy
from itertools import chain
from math import isfinite
from time import perf_counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import nullcontext
from uuid import uuid4

from project_invest.domain.models import (
    BacktestMetrics,
    Candle,
    EntryFilter,
    EvolutionReport,
    MarketRegime,
    StrategyEvaluation,
    StrategyFamily,
    StrategyGenome,
)
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.services.strategy_catalog import FILTERS, catalog_genomes, family_first, intraday_regime_trials
from project_invest.services.strategy_promotion import StrategyPromotionGate
from project_invest.services.compute import process_pool_limit


_worker_context = None


def matched_risk_target(control: StrategyGenome) -> StrategyGenome | None:
    """One shorter profit target for comparison, retaining the original stop and sizing."""
    target = control.stop_loss_pct
    if not .01 <= target < control.take_profit_pct:
        return None
    return control.model_copy(update={"take_profit_pct": target,
                                      "strategy_id": f"{control.strategy_id}-one-risk"})


def trading_rule(genome: StrategyGenome) -> tuple:
    """Identify normalized entry/exit rules independently of IDs and position sizing."""
    common = (genome.family, genome.entry_filter, genome.stop_loss_pct, genome.take_profit_pct)
    if genome.family == StrategyFamily.MEAN_REVERSION:
        return (*common, genome.short_window, genome.long_window, genome.mean_reversion_threshold,
                genome.rsi_entry_threshold, genome.rsi_exit_threshold)
    if genome.family == StrategyFamily.BREAKOUT:
        return (*common, genome.short_window, genome.breakout_lookback, genome.breakout_buffer,
                genome.momentum_threshold, max(.7, .5 * genome.volume_confirmation))
    if genome.family == StrategyFamily.TREND_FOLLOWING:
        return (*common, genome.short_window, genome.long_window, genome.momentum_threshold)
    if genome.family == StrategyFamily.DONCHIAN:
        return (*common, genome.short_window, genome.long_window, genome.midpoint_exit)
    if genome.family in (StrategyFamily.BOLLINGER, StrategyFamily.AROON, StrategyFamily.CCI,
                         StrategyFamily.ROC, StrategyFamily.CHAIKIN_MONEY_FLOW):
        return (*common, genome.long_window)
    return (*common, genome.short_window, genome.long_window)

# Keep family order stable for seeded research runs.
REGIME_MIX = {
    MarketRegime.TRENDING: ((StrategyFamily.TREND_FOLLOWING, StrategyFamily.BREAKOUT, StrategyFamily.MEAN_REVERSION), (60, 25, 15)),
    MarketRegime.SIDEWAYS: ((StrategyFamily.MEAN_REVERSION, StrategyFamily.TREND_FOLLOWING, StrategyFamily.BREAKOUT), (60, 25, 15)),
    MarketRegime.HIGH_VOL: ((StrategyFamily.BREAKOUT, StrategyFamily.TREND_FOLLOWING, StrategyFamily.MEAN_REVERSION), (45, 35, 20)),
    MarketRegime.LOW_VOL: ((StrategyFamily.MEAN_REVERSION, StrategyFamily.TREND_FOLLOWING, StrategyFamily.BREAKOUT), (55, 30, 15)),
}


def _prepare_worker(engine, symbol, candles):
    # Each spawned process receives the immutable candle history once per search.
    global _worker_context
    _worker_context = engine, symbol, candles


def _evaluate_candidate(genome):
    engine, symbol, candles = _worker_context
    return engine._evaluate(symbol, candles, genome)


def _fit_candidate(genome):
    engine, symbol, candles = _worker_context
    return engine._fit(symbol, candles, genome)


class StrategyEvolutionEngine:
    def __init__(
        self,
        backtester: BacktestingEngine,
        signal_engine: StrategySignalEngine,
        population_size: int,
        generations: int,
        seed: int,
        initial_capital: float,
        processes: int = 1,
        compute_mode: str = "cpu",
        promotion_gate: StrategyPromotionGate | None = None,
        crypto_intraday: bool = False,
    ) -> None:
        self.backtester = backtester
        self.signal_engine = signal_engine
        self.population_size = max(len(catalog_genomes()) + 2, population_size)
        self.generations = max(1, generations)
        self.initial_capital = initial_capital
        self.seed = seed
        self.random = random.Random(seed)
        self.processes = processes
        self.compute_mode = compute_mode
        self.promotion_gate = promotion_gate
        self.crypto_intraday = crypto_intraday

    def evolve(
        self,
        symbol: str,
        candles: list[Candle],
        has_position: bool = False,
        seed_genomes: list[StrategyGenome] | None = None,
        market_regime: MarketRegime | None = None,
        catalog_round: int = 0,
    ) -> EvolutionReport:
        session = self
        if self.crypto_intraday:
            # Use the persisted, unwrapped round. Restarts and other symbols must
            # neither repeat a previous round nor advance this market's stream.
            session = copy(self)
            session.random = random.Random(f"crypto:{self.seed}:{symbol}:{catalog_round}")
        return session._search(symbol, candles, has_position, seed_genomes, market_regime, catalog_round)

    def _search(self, symbol, candles, has_position, seed_genomes, market_regime, catalog_round):
        # Keep catalog seeds available even as learned registry candidates accumulate.
        seeds = catalog_genomes(catalog_round)
        catalog_size = len(seeds)
        seed_ids = {genome.strategy_id for genome in seeds}
        rules = {trading_rule(self.signal_engine.normalize_genome(g)) for g in seeds}
        for genome in seed_genomes or ():
            if genome.entry_filter in (EntryFilter.AFTER_DECLINE, EntryFilter.RANGE_BOUND):
                # Fixed regime rules have their own trials, outside the breeding pool.
                continue
            genome = self.signal_engine.normalize_genome(genome)
            key = trading_rule(genome)
            if genome.strategy_id not in seed_ids and key not in rules:
                seeds.append(genome)
                seed_ids.add(genome.strategy_id)
                rules.add(key)
        rechecks = []
        if self.crypto_intraday:
            # Registry ranks can reflect overlapping validation windows. Retest
            # those rules unchanged, outside the population that breeds children.
            rechecks = seeds[catalog_size:]
            seeds = seeds[:catalog_size]
        workers = process_pool_limit(min(self.processes, self.population_size))
        pool_context = ProcessPoolExecutor(
            max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
            initializer=_prepare_worker, initargs=(self, symbol, candles),
        ) if workers > 1 else nullcontext(None)
        with pool_context as executor:
            pending = []
            if self.compute_mode == "cuda":
                pool = [self._random_genome(market_regime) for _ in range(self.population_size * 16)]
                lengths = [self.backtester.initial_training_count(len(candles), g) for g in pool]
                eligible = [g for g, n in zip(pool, lengths, strict=True) if n >= 2]
                if eligible:
                    limit = min(n for n in lengths if n >= 2)
                    if self.crypto_intraday:
                        limit = min(limit, self._common_training_end(len(candles)))
                    training = candles[:limit]
                    learned_slots = (self.population_size - catalog_size) // 2
                    seeds = seeds[:catalog_size + learned_slots]
                    print(f"Research {symbol} | CUDA screening {len(eligible)}/{len(pool)} candidates "
                          f"on {len(training)} training bars | CPU pool {workers}", flush=True)
                    if executor:
                        # These seeds are guaranteed places regardless of GPU rank. Evaluate each once.
                        with ThreadPoolExecutor(max_workers=1) as screen_thread:
                            ranking = screen_thread.submit(self._rank_screened, training, eligible)
                            work = _fit_candidate if self.crypto_intraday and self.generations > 1 else _evaluate_candidate
                            pending = [executor.submit(work, self.signal_engine.normalize_genome(g))
                                       for g in seeds]
                            seeds.extend(ranking.result())
                    else:
                        seeds.extend(self._rank_screened(training, eligible))
                else:
                    print(f"Research {symbol} | No candidate has sufficient walk-forward history for GPU screening", flush=True)
            population = self._build_initial_population(seeds, market_regime)
            print(f"Research {symbol} | CPU validation pool {workers} | {len(population)} candidates "
                  f"in the first of {self.generations} generations", flush=True)
            return self._evolve_population(symbol, candles, population, has_position, executor, catalog_size, pending, rechecks)

    def _rank_screened(self, training, candidates):
        from project_invest.services.compute import screen_candidates
        begin = perf_counter()
        gate = self.backtester.hourly_gate
        scores = screen_candidates(training, candidates, self.backtester.fee_multiplier * 10000,
                                   self.backtester.slippage_multiplier * 10000, "cuda",
                                   self.promotion_gate.thresholds.min_validation_trades if self.promotion_gate else 0,
                                   gate.hourly_entries(training) if gate else None,
                                   require_rule_exits=self.crypto_intraday)
        if len(scores) != len(candidates) or not all(isfinite(score) for score in scores):
            raise ValueError("Incomplete or nonfinite CUDA scores; research ranking stopped")
        print(f"CUDA screen | {len(candidates)} candidates x {len(training)} training bars in "
              f"{perf_counter()-begin:.3f}s", flush=True)
        ranked = [g for _, g in sorted(zip(scores, candidates), key=lambda item: item[0], reverse=True)]
        return family_first(ranked, lambda g: g.family) if self.crypto_intraday else ranked

    def _common_training_end(self, count: int) -> int:
        # Different warmups can move the first validation fold on short
        # histories. The longest normalized MACD needs 297 bars, more than
        # any other intraday rule. Every valid fold begins at least halfway
        # through development, which always spans at least 2/3 of history.
        longest = StrategyGenome(family=StrategyFamily.MACD, long_window=96)
        maximum = self.signal_engine.required_bars(longest)
        return max(count // 3, (count - max(maximum, count // 5, 20)) // 2)

    def _fit(self, symbol, candles, genome):
        end = min(self._common_training_end(len(candles)),
                  self.backtester.initial_training_count(len(candles), genome))
        full, settled = self.backtester.training_metrics(symbol, candles[:end], genome, self.initial_capital)
        score = min(self._metrics_score(full), self._metrics_score(settled))
        return StrategyEvaluation(genome=genome, metrics=settled,
                                  score=self._support_adjusted(score, settled.trades))

    def _breeding_rank(self, trial):
        # Training only. Test two separate shocks on completed rule exits.
        # Neither the final holdout nor Qwen's review is a breeding input.
        stats = trial.metrics.rule_exits
        minimum = self.promotion_gate.thresholds.min_validation_trades if self.promotion_gate else 1
        if (not stats or stats.trades < minimum or stats.cost_drag is None
                or stats.cost_drag < 0 or stats.pnl <= stats.cost_drag):
            return 0, trial.score
        # Keep the original sample requirement even after removing the winner.
        diversified = (stats.trades - 1 >= minimum and stats.wins >= 2
                       and 0 < stats.largest_win < stats.pnl
                       and round(stats.pnl - stats.largest_win, 4) > 0)
        return (2 if diversified else 1), trial.score

    def _paired_targets(self, family_best, tried):
        # Freeze at most three comparisons before opening any validation fold.
        # Shorter targets may spread realized gains over more exits or cut
        # winning runs short. The control and variant face identical gates.
        minimum = self.promotion_gate.thresholds.min_validation_trades if self.promotion_gate else 1
        pairs = []
        for parent in sorted(family_best.values(), key=self._breeding_rank, reverse=True):
            exits = parent.metrics.rule_exits
            if not exits or exits.trades <= minimum or exits.pnl <= 0:
                continue
            paired = matched_risk_target(parent.genome)
            if paired and trading_rule(paired) not in tried:
                tried.add(trading_rule(paired))
                pairs.append(paired)
                if len(pairs) == 3:
                    break
        return pairs

    def _evolve_population(self, symbol, candles, population, has_position, executor, catalog_size, pending,
                           rechecks=()):
        retained = []
        frozen = []
        family_best = {}
        approved = {}
        catalog_trials = []
        tried = {trading_rule(g) for g in population}
        family_order = list(dict.fromkeys(genome.family for genome in population))
        self.random.shuffle(family_order)

        for generation in range(self.generations):
            fitting = self.crypto_intraday and generation + 1 < self.generations
            if self.crypto_intraday:
                frozen.extend(population)
                if not fitting:
                    # Only now open validation. No score, trade count or family
                    # winner from this pass can affect any generated rule.
                    population = frozen
                    population.extend(self._paired_targets(family_best, tried))
                    # Pair the strongest training-only Donchian rule with one
                    # faster exit. Both keep their original entries and limits.
                    breakout = family_best.get(StrategyFamily.DONCHIAN)
                    if breakout is not None and breakout.metrics.trades:
                        control = breakout.genome
                        paired = control.model_copy(update={
                            "midpoint_exit": True, "strategy_id": f"{control.strategy_id}-midpoint",
                        })
                        if trading_rule(paired) not in tried:
                            population.append(paired)
                            tried.add(trading_rule(paired))
                    population.extend(g for g in rechecks if trading_rule(g) not in tried)
                    retained = []
                    family_best = {}
            if executor:
                work = _fit_candidate if fitting else _evaluate_candidate
                remaining = executor.map(work, population[len(pending):])
                new_results = chain((future.result() for future in pending), remaining)
            else:
                evaluate = self._fit if fitting else self._evaluate
                new_results = (evaluate(symbol, candles, genome) for genome in population)
            evaluations = [*retained, *new_results]
            pending = []
            if not fitting and (self.crypto_intraday or generation == 0):
                catalog_trials = evaluations[:catalog_size]
            rank = self._breeding_rank if fitting else lambda item: item.score
            evaluations.sort(key=rank, reverse=True)
            for candidate in evaluations:
                family = candidate.genome.family
                if family not in family_best or rank(candidate) > rank(family_best[family]):
                    family_best[family] = candidate
                # Two validated rules in the same family can enter on different bars.
                if not fitting and self.promotion_gate and self.promotion_gate.assess_validation(candidate).approved:
                    approved[candidate.genome.strategy_id] = candidate

            if generation + 1 == self.generations:
                break

            elite_count = max(2, self.population_size // 4)
            breeders = family_first(evaluations, lambda e: e.genome.family) if self.crypto_intraday else evaluations
            retained = breeders[:elite_count]
            next_population = []
            # Reserve trials for within-family tuning even when one family dominates.
            trials = min(len(family_order), max(1, self.population_size // 4))
            for offset in range(trials):
                family = family_order[(generation * trials + offset) % len(family_order)]
                parent = family_best[family]
                child = self._mutate(parent.genome, keep_family=True)
                evidence = parent.metrics if fitting else parent.validation_metrics
                if (self.promotion_gate and evidence is not None
                        and evidence.trades < self.promotion_gate.thresholds.min_validation_trades):
                    # Try a different entry condition when a filter starves the sample.
                    choices = [rule for rule in FILTERS if rule != parent.genome.entry_filter]
                    child = child.model_copy(update={"entry_filter": self.random.choice(choices)})
                next_population.append(self._distinct(child, tried))

            selection_pool = breeders[: max(3, len(evaluations) // 2)]
            while len(next_population) + len(retained) < self.population_size:
                parent_a = self.random.choice(selection_pool).genome
                parent_b = self.random.choice(selection_pool).genome
                child = self._crossover(parent_a, parent_b)
                if self.random.random() < 0.35:
                    child = self._mutate(child)
                next_population.append(self._distinct(child, tried))

            population = next_population

        champion = evaluations[0]
        regime_trials = []
        if self.crypto_intraday:
            fixed = intraday_regime_trials()
            if executor:
                regime_trials = list(executor.map(_evaluate_candidate, fixed))
            else:
                regime_trials = [self._evaluate(symbol, candles, g) for g in fixed]
            for candidate in regime_trials:
                if self.promotion_gate and self.promotion_gate.assess_validation(candidate).approved:
                    approved[candidate.genome.strategy_id] = candidate
        # Freeze the shortlist and scores before opening the reserved period.
        # The same evaluation objects populate the leaderboard and catalog.
        if self.promotion_gate and self.promotion_gate.require_holdout:
            for candidate in approved.values():
                start = len(self.backtester.development_slice(candles, candidate.genome))
                candidate.holdout_metrics = self.backtester.run(
                    symbol, candles, candidate.genome, self.initial_capital, trade_start_index=start
                ).metrics
        latest_signal = self.signal_engine.generate_signal(champion.genome, candles, has_position=has_position)
        return EvolutionReport(
            symbol=symbol,
            population_size=self.population_size,
            generations=self.generations,
            champion=champion,
            leaderboard=evaluations[:5],
            family_finalists=sorted(family_best.values(), key=lambda item: item.score, reverse=True),
            promotion_finalists=sorted(approved.values(), key=lambda item: item.score, reverse=True),
            catalog_trials=catalog_trials,
            regime_trials=regime_trials,
            latest_signal=latest_signal,
        )

    def _distinct(self, genome, tried):
        # For these oscillator families the entry is completely specified
        # by the period and confirmation. Prefer a fresh confirmation before
        # spending a new training slot on the same entry with different stops.
        # Frozen controls and registry rechecks never pass through this path.
        if self.crypto_intraday and genome.family in (
            StrategyFamily.CHAIKIN_MONEY_FLOW, StrategyFamily.AROON,
            StrategyFamily.CCI, StrategyFamily.ROC,
        ):
            used = {rule[1] for rule in tried
                    if rule[0] == genome.family and rule[4] == genome.long_window}
            unused = [f for f in FILTERS if f not in used]
            if genome.entry_filter in used and unused:
                genome = genome.model_copy(update={"entry_filter": self.random.choice(unused)})
        # A crossover can change unused indicators while duplicating both
        # parents' trades. Mutate an actual rule instead of spending a trial.
        for _ in range(12):
            key = trading_rule(genome)
            if key not in tried:
                tried.add(key)
                return genome
            genome = self._mutate(genome, keep_family=True)
        raise ValueError("Could not generate a distinct strategy rule")

    def _build_initial_population(
        self,
        seed_genomes: list[StrategyGenome],
        market_regime: MarketRegime | None,
    ) -> list[StrategyGenome]:
        population: list[StrategyGenome] = []
        seen: set[str] = set()
        tried = set()

        for genome in seed_genomes:
            normalized = self.signal_engine.normalize_genome(genome)
            key = trading_rule(normalized)
            if normalized.strategy_id in seen or key in tried:
                continue
            tried.add(key)
            population.append(normalized)
            seen.add(normalized.strategy_id)
            if len(population) >= self.population_size:
                return population

        while len(population) < self.population_size:
            genome = self._distinct(self._random_genome(market_regime), tried)
            if genome.strategy_id in seen:
                continue
            population.append(genome)
            seen.add(genome.strategy_id)

        return population

    def _evaluate(self, symbol: str, candles: list[Candle], genome: StrategyGenome) -> StrategyEvaluation:
        development_candles = self.backtester.development_slice(candles, genome)
        full_backtest = self.backtester.run(symbol, development_candles, genome, self.initial_capital)
        validation_metrics = self.backtester.run_walk_forward(
            symbol,
            candles,
            full_backtest.genome,
            self.initial_capital,
        )
        full_score = self._metrics_score(full_backtest.metrics)
        validation_score = self._metrics_score(validation_metrics)
        robustness_score = self._robustness_score(full_backtest.metrics, validation_metrics)
        validation_penalty = 0.25 if validation_metrics.trades == 0 else 0.0
        score = (validation_score * 0.7) + (full_score * 0.3) + robustness_score - validation_penalty
        score = self._support_adjusted(score, validation_metrics.trades)

        return StrategyEvaluation(
            genome=full_backtest.genome,
            metrics=full_backtest.metrics,
            validation_metrics=validation_metrics if self.backtester.initial_training_count(len(candles), genome) else None,
            robustness_score=round(robustness_score, 6),
            score=round(score, 6),
        )

    def _support_adjusted(self, score: float, trades: int) -> float:
        if not self.promotion_gate:
            return score
        minimum = max(1, self.promotion_gate.thresholds.min_validation_trades)
        support = min(1.0, trades / minimum)
        # Penalize small samples without modifying their recorded performance.
        return score - (1 - support) * (1 + max(0.0, score))

    def _random_genome(self, market_regime: MarketRegime | None = None) -> StrategyGenome:
        family = self._choose_family(market_regime)
        # Reserve a share of 15-minute trials for slower, lower-turnover rules.
        slow = self.crypto_intraday and self.random.randrange(3) == 0
        short_window = self.random.randint(3, 12)
        long_window = self.random.randint(short_window + 3, 42)
        if slow:
            short_window = self.random.randint(12, 32)
            long_window = self.random.randint(48, 96)
        elif family == StrategyFamily.MEAN_REVERSION:
            short_window = self.random.randint(3, 10)
            long_window = self.random.randint(max(short_window + 3, 12), 48)
        elif family == StrategyFamily.BREAKOUT:
            short_window = self.random.randint(4, 10)
            long_window = self.random.randint(max(short_window + 4, 14), 52)

        entry_filter = EntryFilter.NONE
        if self.crypto_intraday and self.random.random() < .5:
            choices = [rule for rule in FILTERS if rule != EntryFilter.NONE]
            if family in (StrategyFamily.MEAN_REVERSION, StrategyFamily.BOLLINGER):
                choices.remove(EntryFilter.POSITIVE_CLOSE)
            entry_filter = self.random.choice(choices)

        genome = StrategyGenome(
            family=family,
            entry_filter=entry_filter,
            short_window=short_window,
            long_window=long_window,
            momentum_threshold=round(self.random.uniform(0.0, 0.018), 4),
            mean_reversion_threshold=round(self.random.uniform(0.0005, 0.014), 4),
            rsi_entry_threshold=round(self.random.uniform(34.0, 62.0), 2),
            rsi_exit_threshold=round(self.random.uniform(42.0, 72.0), 2),
            breakout_lookback=self.random.randint(32, 72) if slow else self.random.randint(6, 28),
            breakout_buffer=round(self.random.uniform(0.0, 0.004), 4),
            # The CPU and CUDA rules apply max(0.7, parameter / 2). The old
            # range always collapsed to 0.70. Retain that baseline alongside
            # the prior-average threshold. Mutations explore nearby levels.
            volume_confirmation=(self.random.choice((1.4, 2.0))
                                 if self.crypto_intraday and family == StrategyFamily.BREAKOUT
                                 else round(self.random.uniform(0.65, 1.15), 2)),
            stop_loss_pct=round(self.random.uniform(0.006, 0.03), 4),
            take_profit_pct=round(self.random.uniform(0.012, 0.07), 4),
            risk_fraction=round(self.random.uniform(0.03, 0.16), 4),
        )
        return self.signal_engine.normalize_genome(genome)

    def _choose_family(self, market_regime: MarketRegime | None) -> StrategyFamily:
        if self.random.random() < .2:
            return self.random.choice([StrategyFamily.BOLLINGER, StrategyFamily.MACD, StrategyFamily.DONCHIAN,
                                       StrategyFamily.AROON, StrategyFamily.CHAIKIN_MONEY_FLOW,
                                       StrategyFamily.ROC, StrategyFamily.CCI, StrategyFamily.SMA_CROSS,
                                       StrategyFamily.TWO_HORIZON_MOMENTUM])
        if market_regime is None:
            return self.random.choice(list(StrategyFamily))

        families, weights = REGIME_MIX[market_regime]
        return self.random.choices(families, weights=weights, k=1)[0]

    def _crossover(self, left: StrategyGenome, right: StrategyGenome) -> StrategyGenome:
        family = self.random.choice([left.family, right.family])
        child = StrategyGenome(
            family=family,
            entry_filter=self.random.choice([left.entry_filter, right.entry_filter]),
            short_window=self.random.choice([left.short_window, right.short_window]),
            long_window=self.random.choice([left.long_window, right.long_window]),
            momentum_threshold=round((left.momentum_threshold + right.momentum_threshold) / 2, 4),
            mean_reversion_threshold=round(
                (left.mean_reversion_threshold + right.mean_reversion_threshold) / 2,
                4,
            ),
            rsi_entry_threshold=round((left.rsi_entry_threshold + right.rsi_entry_threshold) / 2, 2),
            rsi_exit_threshold=round((left.rsi_exit_threshold + right.rsi_exit_threshold) / 2, 2),
            breakout_lookback=self.random.choice([left.breakout_lookback, right.breakout_lookback]),
            breakout_buffer=round(self.random.choice([left.breakout_buffer, right.breakout_buffer]), 4),
            volume_confirmation=round((left.volume_confirmation + right.volume_confirmation) / 2, 2),
            stop_loss_pct=round(self.random.choice([left.stop_loss_pct, right.stop_loss_pct]), 4),
            take_profit_pct=round(self.random.choice([left.take_profit_pct, right.take_profit_pct]), 4),
            risk_fraction=round((left.risk_fraction + right.risk_fraction) / 2, 4),
        )
        return self.signal_engine.normalize_genome(child)

    def _mutate(self, genome: StrategyGenome, *, keep_family: bool = False) -> StrategyGenome:
        family = genome.family
        if not keep_family and self.random.random() < 0.12:
            family = self.random.choice(list(StrategyFamily))

        mutations = {
            "family": family,
            "short_window": max(3, genome.short_window + self.random.randint(-4, 3)),
            "long_window": max(genome.short_window + 3, genome.long_window + self.random.randint(-8, 6)),
            "momentum_threshold": round(max(0.0, genome.momentum_threshold + self.random.uniform(-0.006, 0.006)), 4),
            "mean_reversion_threshold": round(
                max(0.0005, genome.mean_reversion_threshold + self.random.uniform(-0.004, 0.004)),
                4,
            ),
            "rsi_entry_threshold": round(max(18.0, genome.rsi_entry_threshold + self.random.uniform(-10.0, 10.0)), 2),
            "rsi_exit_threshold": round(max(35.0, genome.rsi_exit_threshold + self.random.uniform(-10.0, 10.0)), 2),
            "breakout_lookback": max(6, genome.breakout_lookback + self.random.randint(-10, 8)),
            "breakout_buffer": round(max(0.0, genome.breakout_buffer + self.random.uniform(-0.003, 0.003)), 4),
            "volume_confirmation": round(
                max(0.6, genome.volume_confirmation + self.random.uniform(-0.18, 0.18)),
                2,
            ),
            "stop_loss_pct": round(max(0.005, genome.stop_loss_pct + self.random.uniform(-0.008, 0.008)), 4),
            "take_profit_pct": round(max(0.01, genome.take_profit_pct + self.random.uniform(-0.015, 0.015)), 4),
            "risk_fraction": round(max(0.01, genome.risk_fraction + self.random.uniform(-0.04, 0.04)), 4),
        }
        mutated = genome.model_copy(
            update={
                **mutations,
                "strategy_id": f"strat-{uuid4().hex[:10]}",
            }
        )
        return self.signal_engine.normalize_genome(mutated)

    def _metrics_score(self, metrics: BacktestMetrics) -> float:
        trade_penalty = 0.15 if metrics.trades == 0 else 0.0
        trade_bonus = min(0.25, (metrics.trades / 80) * 0.25)
        # A profitable sample with no losses reaches the same bounded score as a large finite ratio.
        capped_factor = 3.0 if metrics.profit_factor is None else min(metrics.profit_factor, 3.0)
        profit_factor_component = capped_factor * 0.15
        return (
            (metrics.total_return * 2.6)
            + (metrics.sharpe_ratio * 0.8)
            + (metrics.win_rate * 0.4)
            + profit_factor_component
            + trade_bonus
            - (metrics.max_drawdown * 1.4)
            - trade_penalty
        )

    def _robustness_score(
        self,
        full_metrics: BacktestMetrics,
        validation_metrics: BacktestMetrics,
    ) -> float:
        if validation_metrics.trades == 0:
            return -0.25

        return_gap = abs(full_metrics.total_return - validation_metrics.total_return)
        sharpe_gap = abs(full_metrics.sharpe_ratio - validation_metrics.sharpe_ratio)
        drawdown_penalty = max(0.0, validation_metrics.max_drawdown - full_metrics.max_drawdown) * 0.8
        trade_coverage = min(1.0, validation_metrics.trades / max(full_metrics.trades, 1))
        stability_bonus = max(0.0, 0.25 - return_gap) + max(0.0, 0.75 - sharpe_gap) * 0.2
        stability_penalty = (return_gap * 1.15) + (sharpe_gap * 0.12) + drawdown_penalty
        return (trade_coverage * 0.15) + stability_bonus - stability_penalty
