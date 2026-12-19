from __future__ import annotations

from dataclasses import asdict
import asyncio

from project_invest.domain.models import (
    Candle,
    CatalogObservation,
    ExecutionOrder,
    OrderStatus,
    ResearchCycleReport,
    ResearchEvent,
    StrategyGenome,
    StrategyRegistryStatus,
    SymbolResearchResult,
    TradeSignal,
    utc_now,
)
from project_invest.execution.base import ExecutionEngine
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.feature_engineering import FeatureEngineeringEngine
from project_invest.services.ingestion import MarketDataIngestionService
from project_invest.services.market_regime import MarketRegimeDetector
from project_invest.services.meta_strategy import MetaStrategySelector
from project_invest.services.multi_timeframe import MultiTimeframeGate, check_spot_confirmation
from project_invest.services.sentiment_overlay import SentimentSignalAdjuster
from project_invest.services.strategy_evolution import StrategyEvolutionEngine
from project_invest.services.strategy_catalog import catalog_genomes, intraday_regime_trials
from project_invest.services.strategy_promotion import StrategyPromotionGate
from project_invest.services.strategy_registry import StrategyRegistryService
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.services.trade_memory import TradeMemoryService
from project_invest.storage.repositories import (
    ActiveStrategyRepository,
    EventLogRepository,
    FeatureRepository,
    ReportRepository,
    StrategyRegistryRepository,
)


class ResearchLab:
    def __init__(
        self,
        ingestion: MarketDataIngestionService,
        feature_engine: FeatureEngineeringEngine,
        evolution_engine: StrategyEvolutionEngine,
        signal_engine: StrategySignalEngine,
        execution_engine: ExecutionEngine,
        promotion_gate: StrategyPromotionGate,
        strategy_registry_service: StrategyRegistryService,
        market_regime_detector: MarketRegimeDetector,
        meta_strategy_selector: MetaStrategySelector,
        multi_timeframe_gate: MultiTimeframeGate | None,
        sentiment_adjuster: SentimentSignalAdjuster | None,
        sentiment_memory_enabled: bool,
        sentiment_memory_lookback: int,
        sentiment_memory_min_records: int,
        active_strategy_repository: ActiveStrategyRepository,
        strategy_registry_repository: StrategyRegistryRepository,
        feature_repository: FeatureRepository,
        report_repository: ReportRepository,
        event_log_repository: EventLogRepository,
        trade_memory_service: TradeMemoryService | None,
        interval: str,
        lookback_bars: int,
        confirmation_lookback_bars: int,
        default_symbols: list[str],
    ) -> None:
        self.ingestion = ingestion
        self.feature_engine = feature_engine
        self.evolution_engine = evolution_engine
        self.signal_engine = signal_engine
        self.execution_engine = execution_engine
        self.promotion_gate = promotion_gate
        self.strategy_registry_service = strategy_registry_service
        self.market_regime_detector = market_regime_detector
        self.meta_strategy_selector = meta_strategy_selector
        self.multi_timeframe_gate = multi_timeframe_gate
        self.sentiment_adjuster = sentiment_adjuster
        self.sentiment_memory_enabled = sentiment_memory_enabled
        self.sentiment_memory_lookback = sentiment_memory_lookback
        self.sentiment_memory_min_records = sentiment_memory_min_records
        self.active_strategy_repository = active_strategy_repository
        self.strategy_registry_repository = strategy_registry_repository
        self.feature_repository = feature_repository
        self.report_repository = report_repository
        self.event_log_repository = event_log_repository
        self.trade_memory_service = trade_memory_service
        self.interval = interval
        self.lookback_bars = lookback_bars
        self.confirmation_lookback_bars = confirmation_lookback_bars
        self.default_symbols = default_symbols

    async def run_cycle(
        self,
        symbols: list[str] | None = None,
        execute_trades: bool = False,
    ) -> ResearchCycleReport:
        with self.report_repository.exclusive_operation("research-cycle"):
            return await self._run_cycle(symbols, execute_trades)

    async def _run_cycle(self, symbols=None, execute_trades=False) -> ResearchCycleReport:
        if execute_trades:
            raise ValueError("Research cycles cannot execute trades. Use the dedicated paper-trading cycle.")
        active_symbols = list(dict.fromkeys(symbols or self.default_symbols))
        started_at = utc_now()
        results: list[SymbolResearchResult] = []
        previous = self.report_repository.load_latest_report(stream="research")
        catalog_rounds = dict(previous.catalog_rounds) if previous else {}
        observations = dict(previous.catalog_observations) if previous else {}
        latest_prices: dict[str, float] = {}
        symbol_data_errors: dict[str, str] = {}
        provider_name = getattr(self.ingestion.primary_provider, "name", "unknown")

        for symbol in active_symbols:
            try:
                source, candles = await self._research_candles(symbol, self.interval, self.lookback_bars)
                confirmation_candles = {}
                if self.multi_timeframe_gate:
                    for interval in dict.fromkeys(self.multi_timeframe_gate.intervals):
                        if interval != self.interval:
                            _, confirmation_candles[interval] = await self._research_candles(
                                symbol, interval, self.confirmation_lookback_bars)
                            check_spot_confirmation(candles[-1], self.interval, confirmation_candles[interval][-1], interval)
            except MarketDataProviderError as exc:
                symbol_data_errors[symbol] = str(exc)[:200]
                continue
            # A verified in-memory hit still belongs to the original spot feed.
            provider_name = candles[-1].data_source if self.evolution_engine.crypto_intraday else source
            features = self.feature_engine.build_feature_rows(candles)
            self.feature_repository.store_features(symbol, self.interval, features)
            latest_feature = features[-1] if features else None

            current_portfolio = self.execution_engine.get_portfolio(latest_prices)
            existing_position = current_portfolio.positions.get(symbol)
            active_genome = self.active_strategy_repository.load_active_strategy(symbol)
            strategy_registry = self.strategy_registry_repository.load_strategy_registry(symbol)

            market_regime = self.market_regime_detector.detect(candles)
            # Even the longest eligible warmup leaves at least two thirds for
            # development, half of which precedes validation. Only this common
            # prefix may steer generation. Live selection uses today's regime.
            training_regime = self.market_regime_detector.detect(candles[:len(candles)//3])
            catalog_round = catalog_rounds.get(symbol, 0)
            excluded = {g.strategy_id for g in (*catalog_genomes(catalog_round), *intraday_regime_trials())}
            rechecks = []
            if (self.evolution_engine.crypto_intraday and previous is not None
                    and previous.interval == self.interval and previous.provider == provider_name):
                # A previously eligible rule can rank below the registry cut.
                # Carry only the parameters, never its old scores or permission.
                excluded.update(e.genome.strategy_id for e in strategy_registry
                                if e.status == StrategyRegistryStatus.RETIRED)
                prior = next((r.evolution for r in previous.results if r.symbol == symbol), None)
                if prior:
                    for trial in prior.promotion_finalists:
                        recent = trial.holdout_metrics
                        # Legacy finalists lack an exit breakdown. Their parameters
                        # may be rerun once, but never authorize a new paper buy.
                        legacy = recent is not None and recent.rule_exits is None and recent.total_return > 0
                        if trial.genome.strategy_id not in excluded and (legacy or self.promotion_gate.assess(trial).approved):
                            rechecks.append(trial.genome)
                            excluded.add(trial.genome.strategy_id)
                            if len(rechecks) >= self.strategy_registry_service.max_seed_genomes:
                                break
            seed_genomes = rechecks + self.strategy_registry_service.seed_genomes(
                strategy_registry,
                limit=max(2, self.evolution_engine.population_size // 3),
                exclude_ids=excluded,
            )
            evolution = await asyncio.to_thread(self.evolution_engine.evolve,
                symbol,
                candles,
                has_position=False,
                seed_genomes=seed_genomes,
                market_regime=training_regime,
                catalog_round=catalog_round,
            )
            catalog_rounds[symbol] = catalog_round + 1
            observed = observations.setdefault(symbol, {}).copy()
            checked_at = utc_now()
            for trial in evolution.catalog_trials:
                metrics = trial.validation_metrics
                assessment = self.promotion_gate.assess(trial)
                observed[trial.genome.strategy_id] = CatalogObservation(
                    promotion_approved=assessment.approved, promotion_reason=assessment.reason,
                    checked_at=checked_at, last_input_candle=candles[-1].timestamp,
                    source=candles[-1].data_source, interval=self.interval,
                    validation_return=metrics.total_return if metrics else None,
                    validation_trades=metrics.trades if metrics else None)
            observations[symbol] = observed

            executed_genome = active_genome
            if existing_position is not None:
                if executed_genome is None:
                    executed_genome = evolution.champion.genome
                latest_signal = self.signal_engine.generate_signal(executed_genome, candles, has_position=True)
            else:
                evaluations = evolution.selection_candidates()
                meta_selected, meta_reason = self.meta_strategy_selector.select(
                    evaluations,
                    strategy_registry,
                    market_regime,
                )
                selected_evaluation = meta_selected or evolution.champion
                executed_genome = selected_evaluation.genome
                raw_signal = self.signal_engine.generate_signal(executed_genome, candles, has_position=False)
                latest_signal = self.promotion_gate.apply(selected_evaluation, raw_signal)
                evolution = evolution.model_copy(
                    update={
                        "meta_selected": meta_selected,
                        "meta_reason": meta_reason,
                    }
                )

            alignments = []
            if self.multi_timeframe_gate and confirmation_candles:
                latest_signal, alignments = self.multi_timeframe_gate.apply(latest_signal, confirmation_candles)
            if self.sentiment_adjuster is not None:
                memory_edge = None
                if self.sentiment_memory_enabled and self.trade_memory_service is not None:
                    memory_edge = self.trade_memory_service.evaluate_sentiment_edge(
                        symbol=symbol,
                        strategy_family=executed_genome.family if executed_genome is not None else None,
                        sentiment_score=latest_feature.sentiment_score if latest_feature else None,
                        news_intensity=latest_feature.news_intensity if latest_feature else None,
                        lookback=self.sentiment_memory_lookback,
                        min_records=self.sentiment_memory_min_records,
                        as_of=started_at,
                    )
                latest_signal = self.sentiment_adjuster.apply(latest_signal, latest_feature, memory_edge)
            evolution = evolution.model_copy(update={"latest_signal": latest_signal, "market_regime": market_regime})
            latest_price = candles[-1].close
            latest_prices[symbol] = latest_price
            order = self._shadow_order(evolution.latest_signal, latest_price, executed_genome)
            position_active = symbol in current_portfolio.positions

            updated_registry = self.strategy_registry_service.update_registry(
                symbol=symbol,
                previous_entries=strategy_registry,
                evolution=evolution,
                executed_genome=executed_genome,
                latest_order=order,
                position_active=position_active,
                finished_at=utc_now(),
            )
            self.strategy_registry_repository.save_strategy_registry(symbol, updated_registry)

            event = ResearchEvent(
                symbol=symbol,
                strategy_id=executed_genome.strategy_id,
                regime=market_regime,
                strategy_family=executed_genome.family,
                meta_reason=evolution.meta_reason,
                timeframe_alignment=[asdict(item) for item in alignments] if alignments else None,
                signal_action=latest_signal.action,
                signal_confidence=latest_signal.confidence,
                signal_reason=latest_signal.reason,
                order_action=order.action,
                order_status=order.status,
                order_note=order.note,
                price=latest_price,
                realized_pnl=order.realized_pnl,
                rsi_14=latest_feature.rsi_14 if latest_feature else None,
                momentum_5=latest_feature.momentum_5 if latest_feature else None,
                volatility_10=latest_feature.volatility_10 if latest_feature else None,
                sma_20=latest_feature.sma_20 if latest_feature else None,
                ema_12=latest_feature.ema_12 if latest_feature else None,
                sentiment_score=latest_feature.sentiment_score if latest_feature else None,
                news_intensity=latest_feature.news_intensity if latest_feature else None,
            )
            self.event_log_repository.append_event(event)

            results.append(
                SymbolResearchResult(
                    symbol=symbol,
                    candles_collected=len(candles),
                    feature_rows=len(features),
                    executed_strategy_id=executed_genome.strategy_id,
                    evolution=evolution,
                    latest_order=order,
                )
            )

        if symbol_data_errors and not results:
            raise MarketDataProviderError("Research data unavailable for all requested symbols. " + "; ".join(
                f"{symbol}: {reason}" for symbol, reason in symbol_data_errors.items()))
        portfolio = self.execution_engine.get_portfolio(latest_prices)
        report = ResearchCycleReport(
            started_at=started_at,
            finished_at=utc_now(),
            provider=provider_name,
            interval=self.interval,
            symbols=active_symbols,
            results=results,
            symbol_data_errors=symbol_data_errors,
            portfolio=portfolio,
            catalog_rounds=catalog_rounds,
            catalog_observations=observations,
        )
        self.report_repository.save_latest_report(report, stream="research")
        return report

    async def _research_candles(self, symbol: str, interval: str, limit: int) -> tuple[str, list[Candle]]:
        source, candles = await self.ingestion.ingest_symbol(symbol, interval, limit)
        error = self.ingestion.last_fetch_errors.get((symbol, interval))
        if error or not candles:
            raise MarketDataProviderError(f"{interval}: {error or 'No completed candles.'}")
        return source, candles

    def _shadow_order(
        self,
        signal: TradeSignal,
        market_price: float,
        genome: StrategyGenome,
    ) -> ExecutionOrder:
        return ExecutionOrder(
            mode=self.execution_engine.mode,
            symbol=signal.symbol,
            action=signal.action,
            status=OrderStatus.SKIPPED,
            quantity=0,
            requested_price=market_price,
            fee_paid=0.0,
            realized_pnl=0.0,
            note="Research-only cycle (no execution).",
            strategy_id=genome.strategy_id,
        )
