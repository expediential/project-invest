from __future__ import annotations

from dataclasses import asdict
import asyncio
from time import perf_counter
from datetime import timedelta
from project_invest.domain.instruments import RESOLUTIONS
from project_invest.providers.base import MarketDataProviderError
from project_invest.storage.operation_lock import OperationBusyError

from project_invest.domain.models import (
    Candle,
    EvolutionReport,
    OrderStatus,
    ResearchCycleReport,
    ResearchEvent,
    SignalAction,
    StrategyEvaluation,
    StrategyGenome,
    SymbolResearchResult,
    TradeSignal,
    utc_now,
)
from project_invest.execution.base import ExecutionEngine
from project_invest.services.feature_engineering import FeatureEngineeringEngine
from project_invest.services.ingestion import MarketDataIngestionService
from project_invest.services.market_regime import MarketRegimeDetector
from project_invest.services.meta_strategy import MetaStrategySelector
from project_invest.services.multi_timeframe import MultiTimeframeGate, check_spot_confirmation
from project_invest.services.sentiment_overlay import SentimentSignalAdjuster
from project_invest.services.trade_memory import TradeMemoryService
from project_invest.services.strategy_promotion import StrategyPromotionGate, largest_win_dependent
from project_invest.services.strategy_registry import StrategyRegistryService
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.services.universe import market_for_symbol
from project_invest.storage.repositories import (
    ActiveStrategyRepository,
    EventLogRepository,
    FeatureRepository,
    ReportRepository,
    StrategyRegistryRepository,
)


class TradingLab:
    def __init__(
        self,
        ingestion: MarketDataIngestionService,
        feature_engine: FeatureEngineeringEngine,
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
        execution_markets: list[str],
        allow_mock_data: bool,
        decision_evidence=None,
        evidence_learning_enabled: bool = True,
        research_max_age_seconds: int | None = None,
    ) -> None:
        self.ingestion = ingestion
        self.feature_engine = feature_engine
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
        self.execution_markets = {market.upper() for market in execution_markets}
        self.allow_mock_data = allow_mock_data
        self.decision_evidence = decision_evidence
        self.evidence_learning_enabled = evidence_learning_enabled
        self.research_max_age_seconds = research_max_age_seconds
        self.last_cycle_diagnostics: dict[str, object] = {}
        self._cycle_lock = asyncio.Lock()

    async def run_cycle(self, symbols: list[str] | None = None) -> ResearchCycleReport:
        if self._cycle_lock.locked():
            raise OperationBusyError("A paper-trading check is already running in this process")
        async with self._cycle_lock:
            with self.report_repository.exclusive_operation("paper-trading"):
                return await self._run_cycle(symbols)

    async def _run_cycle(self, symbols: list[str] | None = None) -> ResearchCycleReport:
        self.execution_engine.recover()
        committed_orders = self.report_repository.load_trades()
        if self.trade_memory_service is not None:
            self.trade_memory_service.reconcile_fills(committed_orders)
        active_symbols = list(dict.fromkeys(symbols or self.default_symbols))
        started_at = utc_now()
        cycle_clock = perf_counter()
        confirmation_requests = 0
        evidence_errors: list[str] = []
        symbol_data_errors: dict[str, str] = {}
        results: list[SymbolResearchResult] = []
        latest_prices: dict[str, float] = {}
        price_observed_at = {}
        provider_name = getattr(self.ingestion.primary_provider, "name", "unknown")
        latest_report = self.report_repository.load_latest_report(stream="research")
        # Allow a scheduled refresh its full execution budget. A previous
        # session's expired approval must not authorize a buy after downtime.
        expired = False
        if latest_report is not None and self.research_max_age_seconds is not None:
            finished = latest_report.finished_at
            expired = (finished.utcoffset() is None or
                       not 0 <= (started_at - finished).total_seconds() <= self.research_max_age_seconds)
            if expired:
                latest_report = None
        report_results = {item.symbol: item for item in latest_report.results} if latest_report else {}
        previous_trading = self.report_repository.load_latest_report(stream="trading")
        filled_candles = dict(getattr(previous_trading, "filled_candles", {}))
        for order in committed_orders:
            if order.status == OrderStatus.FILLED and order.candle_at:
                filled_candles[order.symbol] = max(order.candle_at, filled_candles.get(order.symbol, order.candle_at))

        for symbol in active_symbols:
            try:
                provider_name, candles = await self.ingestion.ingest_symbol(symbol, self.interval, self.lookback_bars)
                candles = self._completed_candles(candles, self.interval)
                self._assert_tradable_market_data(symbol, candles)
            except MarketDataProviderError as exc:
                symbol_data_errors[symbol] = str(exc)[:200]
                continue
            features = self.feature_engine.build_feature_rows(candles)
            self.feature_repository.store_features(symbol, self.interval, features)
            latest_feature = features[-1] if features else None
            confirmation_candles: dict[str, list[Candle]] = {}

            current_portfolio = self.execution_engine.get_portfolio(latest_prices)
            existing_position = current_portfolio.positions.get(symbol)
            active_genome = self.active_strategy_repository.load_active_strategy(symbol)
            if existing_position is None and active_genome is not None:
                self.active_strategy_repository.delete_active_strategy(symbol)
                active_genome = None

            market_regime = self.market_regime_detector.detect(candles)
            evidence_error = None
            shadow_bias = {}
            fetch_error = self.ingestion.last_fetch_errors.get((symbol, self.interval))
            if self.decision_evidence is not None:
                try:
                    if not fetch_error:
                        self.decision_evidence.settle(symbol, self.interval, candles)
                    if self.evidence_learning_enabled:
                        shadow_bias = self.decision_evidence.learning(symbol, self.interval,
                            candles[-1].data_source, market_regime.value, as_of=started_at)["bias"]
                except Exception as exc:
                    evidence_error = f"Decision evidence unavailable: {type(exc).__name__}: {str(exc)[:160]}"
            strategy_registry = self.strategy_registry_repository.load_strategy_registry(symbol)
            base_evolution = report_results.get(symbol).evolution if report_results.get(symbol) else None

            evolution = base_evolution or self._fallback_evolution(
                symbol, "research expired or has an invalid timestamp. Waiting for a fresh cycle."
                if expired else getattr(latest_report, "symbol_data_errors", {}).get(symbol)
            )
            latest_signal: TradeSignal

            if existing_position is not None:
                executed_genome = active_genome or existing_position.entry_genome or evolution.champion.genome
                latest_signal = self.signal_engine.generate_signal(executed_genome, candles, has_position=True)
                move = candles[-1].close / existing_position.average_price - 1
                if move <= -executed_genome.stop_loss_pct or move >= executed_genome.take_profit_pct:
                    latest_signal = TradeSignal(symbol=symbol, action=SignalAction.SELL, confidence=1,
                        strategy_id=executed_genome.strategy_id,
                        reason="Paper exit: completed-candle stop loss or take profit reached.")
            else:
                if base_evolution is not None:
                    evaluations = evolution.selection_candidates()
                    closed, exact = self.trade_memory_service.outcome_bias_groups(symbol, started_at) if self.trade_memory_service else ({}, {})
                    strategy_bias = {}
                    for evaluation in evaluations:
                        genome = evaluation.genome
                        family = genome.family.value
                        adjustment = exact.get(genome.strategy_id, closed.get(family, 0)) + shadow_bias.get(family, 0)
                        if adjustment:
                            strategy_bias[genome.strategy_id] = adjustment
                    approved = [item for item in evaluations if self.promotion_gate.assess(item).approved]
                    signals = {item.genome.strategy_id: self.signal_engine.generate_signal(
                        item.genome, candles, has_position=False) for item in approved}
                    entries = [item for item in approved if signals[item.genome.strategy_id].action == SignalAction.BUY]
                    meta_selected, meta_reason = self.meta_strategy_selector.select(
                        entries or approved or evaluations,
                        strategy_registry,
                        market_regime,
                        strategy_bias=strategy_bias,
                    )
                    selected = meta_selected or evolution.champion
                    executed_genome = selected.genome
                    raw_signal = signals.get(executed_genome.strategy_id) or self.signal_engine.generate_signal(
                        executed_genome, candles, has_position=False)
                    latest_signal = self.promotion_gate.apply(selected, raw_signal)
                    if not approved and latest_signal.action == SignalAction.HOLD:
                        failure = self.promotion_gate.assess(selected).reason
                        dependent = sum(largest_win_dependent(e.holdout_metrics) for e in evaluations
                                        if e.holdout_metrics is not None)
                        if dependent:
                            failure += f" Holdouts relying on the largest win: {dependent}."
                        latest_signal = latest_signal.model_copy(update={"reason":
                            f"No validated entry strategy (0 of {len(evaluations)} approved). Top candidate: {failure}"})
                    elif approved and not entries:
                        latest_signal = latest_signal.model_copy(update={"reason":
                            f"Waiting for an entry from {len(approved)} validated "
                            f"{'strategy' if len(approved) == 1 else 'strategies'}. {raw_signal.reason}"})
                    evolution = evolution.model_copy(
                        update={
                            "meta_selected": meta_selected,
                            "meta_reason": meta_reason,
                        }
                    )
                else:
                    executed_genome = evolution.champion.genome
                    latest_signal = evolution.latest_signal

            alignments = []
            last_fill = filled_candles.get(symbol)
            if last_fill is not None and candles[-1].timestamp <= last_fill and latest_signal.action != SignalAction.HOLD:
                latest_signal = latest_signal.model_copy(update={"action":SignalAction.HOLD,"confidence":0,
                    "reason":"A paper fill already used this completed candle; waiting for new market evidence."})
            latest_signal = self._apply_execution_market_gate(latest_signal, existing_position is not None)
            step = RESOLUTIONS.get(self.interval, 86400)
            data_is_stale = bool(fetch_error) or (utc_now() - candles[-1].timestamp).total_seconds() > step * 3
            if data_is_stale:
                state = getattr(self.ingestion.primary_provider, "market_states", {}).get(symbol)
                reason = (
                    f"Market-data refresh failed: {fetch_error}. Automatic checks will retry; cached prices cannot authorize a fill."
                    if fetch_error else
                    "Market session is closed; waiting for the next session's completed candle. Quotes show the last reported price."
                    if state == "closed" else
                    "Provider has not supplied a fresh completed candle; automatic checks will retry. See the quote feed for current prices and timestamps."
                )
                latest_signal = latest_signal.model_copy(update={"action": SignalAction.HOLD, "confidence": 0.0,
                    "reason": reason})
            if latest_signal.action == SignalAction.BUY and self.multi_timeframe_gate:
                intervals = list(dict.fromkeys(self.multi_timeframe_gate.intervals))
                semaphore = asyncio.Semaphore(3)
                async def fetch_confirmation(interval):
                    if interval == self.interval:
                        if len(candles) < self.multi_timeframe_gate.long_window:
                            raise ValueError("Insufficient confirmation history")
                        return interval, candles
                    async with semaphore:
                        _, rows = await asyncio.wait_for(self.ingestion.ingest_symbol(
                            symbol, interval, self.confirmation_lookback_bars), timeout=20)
                        if (symbol, interval) in self.ingestion.last_fetch_errors:
                            raise MarketDataProviderError(f"{interval} confirmation refresh failed")
                        rows = self._completed_candles(rows, interval)
                        self._assert_tradable_market_data(symbol, rows)
                        check_spot_confirmation(candles[-1], self.interval, rows[-1], interval)
                        if (utc_now()-rows[-1].timestamp).total_seconds() > RESOLUTIONS.get(interval,86400)*3:
                            raise ValueError("Stale confirmation history")
                        if len(rows) < self.multi_timeframe_gate.long_window:
                            raise ValueError("Insufficient confirmation history")
                        return interval, rows
                confirmation_requests += sum(interval != self.interval for interval in intervals)
                try:
                    fetched = await asyncio.gather(*(fetch_confirmation(interval) for interval in intervals), return_exceptions=True)
                    failure = next((value for value in fetched if isinstance(value, BaseException)), None)
                    if failure:
                        raise failure
                    confirmation_candles = dict(fetched)
                except Exception as exc:
                    latest_signal = latest_signal.model_copy(update={"action": SignalAction.HOLD, "confidence": 0.0,
                        "reason": f"Confirmation data unavailable; buy deferred: {str(exc)[:160] or type(exc).__name__}"})
            if self.multi_timeframe_gate and confirmation_candles:
                latest_signal, alignments = self.multi_timeframe_gate.apply(latest_signal, confirmation_candles)
            if self.sentiment_adjuster is not None:
                memory_edge = None
                if self.sentiment_memory_enabled and self.trade_memory_service is not None:
                    memory_edge = self.trade_memory_service.evaluate_sentiment_edge(
                        symbol=symbol,
                        strategy_family=executed_genome.family,
                        sentiment_score=latest_feature.sentiment_score if latest_feature else None,
                        news_intensity=latest_feature.news_intensity if latest_feature else None,
                        lookback=self.sentiment_memory_lookback,
                        min_records=self.sentiment_memory_min_records,
                        as_of=started_at,
                    )
                latest_signal = self.sentiment_adjuster.apply(latest_signal, latest_feature, memory_edge)

            latest_signal = self._apply_execution_market_gate(latest_signal, existing_position is not None)

            latest_price = candles[-1].close
            # Fetching confirmation can straddle a 15m boundary. Wait for the
            # next verified bar instead of filling against the superseded quote.
            if (not data_is_stale and candles[-1].data_source == "binance_public_spot"
                    and utc_now() >= candles[-1].timestamp + timedelta(seconds=2 * step)):
                data_is_stale = True
                latest_signal = latest_signal.model_copy(update={"action": SignalAction.HOLD, "confidence": 0.0,
                    "reason": "Another spot candle has closed. Waiting for its verified price."})
            if not data_is_stale:
                latest_prices[symbol] = latest_price
                price_observed_at[symbol] = candles[-1].timestamp + timedelta(seconds=step)
            candle_reference = {"candle_at": candles[-1].timestamp, "candle_source": candles[-1].data_source,
                                "candle_interval": self.interval, "candle_witness": candles[-1].witness}
            latest_signal = latest_signal.model_copy(update=candle_reference)
            evolution = evolution.model_copy(update={"latest_signal": latest_signal, "market_regime": market_regime})
            if self.decision_evidence is not None and not data_is_stale and evidence_error is None:
                try:
                    self.decision_evidence.capture(symbol, self.interval, candles, market_regime.value,
                        latest_signal, existing_position is not None, self.signal_engine,
                        evaluations=evolution.selection_candidates() if base_evolution else (),
                        promotion_gate=self.promotion_gate)
                except Exception as exc:
                    evidence_error = f"Decision evidence unavailable: {type(exc).__name__}: {str(exc)[:160]}"
            if evidence_error:
                evidence_errors.append(f"{symbol}: {evidence_error}")
            order = self.execution_engine.execute(latest_signal, latest_price, executed_genome)
            if order.status != OrderStatus.FILLED:
                order = order.model_copy(update=candle_reference)
            post_order_portfolio = self.execution_engine.get_portfolio(latest_prices)
            position_active = symbol in post_order_portfolio.positions

            if existing_position is not None and active_genome is None:
                self.active_strategy_repository.save_active_strategy(symbol, executed_genome)

            if order.status == OrderStatus.FILLED:
                filled_candles[symbol] = candles[-1].timestamp
                if order.action == SignalAction.BUY:
                    self.active_strategy_repository.save_active_strategy(symbol, executed_genome)
                elif order.action == SignalAction.SELL:
                    self.active_strategy_repository.delete_active_strategy(symbol)

                # The research worker already recorded the evaluations. Replaying
                # them on every HOLD ages unrelated seeds and overwrites newer scores.
                updated_registry = self.strategy_registry_service.update_registry(
                    symbol=symbol,
                    previous_entries=strategy_registry,
                    evolution=evolution,
                    executed_genome=executed_genome,
                    latest_order=order,
                    position_active=position_active,
                    finished_at=utc_now(),
                    research_cycle=False,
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
            if self.trade_memory_service is not None:
                self.trade_memory_service.capture(event, order)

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
            raise MarketDataProviderError("No instruments could be checked: " + "; ".join(
                f"{symbol}: {reason}" for symbol, reason in symbol_data_errors.items()))
        portfolio = self.execution_engine.get_portfolio(latest_prices)
        portfolio = portfolio.model_copy(update={"positions": {
            symbol: position.model_copy(update={"last_price_at": price_observed_at[symbol]})
            if symbol in price_observed_at else position
            for symbol, position in portfolio.positions.items()
        }})
        self.execution_engine.record_portfolio(portfolio)
        report = ResearchCycleReport(
            research_snapshot_id=getattr(latest_report, "report_id", None),
            started_at=started_at,
            finished_at=utc_now(),
            provider=provider_name,
            interval=self.interval,
            symbols=active_symbols,
            results=results,
            portfolio=portfolio,
            filled_candles=filled_candles,
            symbol_data_errors=symbol_data_errors,
            decision_evidence_error="; ".join(evidence_errors) or None,
        )
        self.report_repository.save_latest_report(report, stream="trading")
        self.last_cycle_diagnostics = {"duration_seconds": perf_counter()-cycle_clock,
            "symbols_evaluated": len(results), "confirmation_requests": confirmation_requests,
            "completed_at": report.finished_at.isoformat()}
        return report

    def _fallback_genome(self, symbol: str) -> StrategyGenome:
        return StrategyGenome(strategy_id=f"strat-bootstrap-{symbol}")

    def _fallback_evolution(self, symbol: str, research_error: str | None = None) -> EvolutionReport:
        genome = self._fallback_genome(symbol)
        evaluation = StrategyEvaluation(
            genome=genome,
            metrics=None,
            score=0.0,
        )
        signal = TradeSignal(
            symbol=symbol,
            action=SignalAction.HOLD,
            confidence=0.0,
            reason=(f"Entry deferred. Latest research could not verify {symbol} data: {research_error}"
                    if research_error else "No research results yet. Run a research cycle first."),
            strategy_id=genome.strategy_id,
        )
        return EvolutionReport(
            symbol=symbol,
            population_size=0,
            generations=0,
            champion=evaluation,
            leaderboard=[],
            latest_signal=signal,
        )

    def _apply_execution_market_gate(self, signal: TradeSignal, has_position: bool) -> TradeSignal:
        if signal.action != SignalAction.BUY or has_position:
            return signal

        market = market_for_symbol(signal.symbol)
        if not self.execution_markets or self._is_execution_market_allowed(market):
            return signal

        return signal.model_copy(
            update={
                "action": SignalAction.HOLD,
                "confidence": 0.0,
                "reason": f"Execution market gate blocked buy: {market} is research-only in the current portfolio.",
            }
        )

    def _is_execution_market_allowed(self, market: str) -> bool:
        if market in self.execution_markets:
            return True
        if market in {"NASDAQ", "NYSE"} and "US" in self.execution_markets:
            return True
        if market == "US" and ("NASDAQ" in self.execution_markets or "NYSE" in self.execution_markets):
            return True
        return False

    def _assert_tradable_market_data(self, symbol: str, candles: list[Candle]) -> None:
        if not candles:
            raise MarketDataProviderError(f"{symbol}: no completed market data is available for paper execution.")
        if any(candle.data_source == "mock" for candle in candles) and not self.allow_mock_data:
            raise MarketDataProviderError(f"{symbol}: mock-origin data is not eligible for paper execution.")
        if any(candle.data_source == "unknown" for candle in candles) and not self.allow_mock_data:
            raise MarketDataProviderError(f"{symbol}: market-data provenance is unknown; paper execution is blocked.")

    def _completed_candles(self, candles: list[Candle], interval: str) -> list[Candle]:
        seconds = RESOLUTIONS.get(interval)
        if seconds is None:
            raise ValueError("Unsupported paper-decision candle interval")
        now = utc_now()
        return [bar for bar in candles if bar.timestamp + timedelta(seconds=seconds) <= now]
