from __future__ import annotations

from dataclasses import dataclass

from project_invest.config import Settings, settings
from project_invest.domain.models import ExecutionMode, RiskLimits
from project_invest.domain.instruments import RESOLUTIONS
from project_invest.execution.base import ExecutionEngine
from project_invest.execution.paper import PaperExecutionEngine
from project_invest.providers.mock import MockMarketDataProvider
from project_invest.providers.yahoo import YahooFinanceProvider
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.services.analytics import AnalyticsService
from project_invest.services.decision_evidence import DecisionEvidence
from project_invest.services.backtesting import BacktestingEngine
from project_invest.services.feature_engineering import FeatureEngineeringEngine
from project_invest.services.ingestion import MarketDataIngestionService
from project_invest.services.market_regime import MarketRegimeDetector
from project_invest.services.meta_strategy import MetaStrategySelector
from project_invest.services.multi_timeframe import MultiTimeframeGate
from project_invest.services.paper_trading import PaperBroker
from project_invest.services.portfolio_optimization import PortfolioOptimizer
from project_invest.services.research_lab import ResearchLab
from project_invest.services.risk import RiskManager
from project_invest.services.strategy_evolution import StrategyEvolutionEngine
from project_invest.services.strategy_promotion import PromotionThresholds, StrategyPromotionGate
from project_invest.services.strategy_registry import StrategyRegistryService
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.services.sentiment import LocalSentimentProvider, NeutralSentimentProvider
from project_invest.services.sentiment_overlay import SentimentSignalAdjuster
from project_invest.services.trade_memory import TradeMemoryService
from project_invest.services.trading_lab import TradingLab
from project_invest.services.universe import resolve_symbols
from project_invest.storage.factory import build_storage
from project_invest.storage.repositories import ResearchStorage


@dataclass
class ServiceContainer:
    settings: Settings
    storage: ResearchStorage
    ingestion: MarketDataIngestionService
    feature_engine: FeatureEngineeringEngine
    signal_engine: StrategySignalEngine
    backtester: BacktestingEngine
    evolution_engine: StrategyEvolutionEngine
    execution_engine: ExecutionEngine
    promotion_gate: StrategyPromotionGate
    strategy_registry: StrategyRegistryService
    trade_memory: TradeMemoryService
    market_regime: MarketRegimeDetector
    meta_strategy: MetaStrategySelector
    sentiment_adjuster: SentimentSignalAdjuster
    research_lab: ResearchLab
    trading_lab: TradingLab
    optimizer: PortfolioOptimizer
    analytics: AnalyticsService
    decision_evidence: DecisionEvidence | None = None

    def close(self) -> None:
        self.storage.close()


def build_container(active_settings: Settings | None = None) -> ServiceContainer:
    current_settings = active_settings or settings
    storage = build_storage(current_settings)

    primary_provider = _build_market_provider(current_settings.market_data_provider)
    if isinstance(primary_provider, BinanceSpotProvider):
        primary_provider.history_root = current_settings.data_root / "binance-history"
    ingestion = MarketDataIngestionService(primary_provider, storage)

    if current_settings.sentiment_provider == "local":
        sentiment_provider = LocalSentimentProvider(current_settings.sentiment_data_root)
    else:
        sentiment_provider = NeutralSentimentProvider()
    sentiment_adjuster = SentimentSignalAdjuster(
        min_intensity=current_settings.sentiment_min_intensity,
        confidence_boost=current_settings.sentiment_confidence_boost,
        confidence_penalty=current_settings.sentiment_confidence_penalty,
        reversal_block_threshold=current_settings.sentiment_reversal_block_threshold,
    )
    feature_engine = FeatureEngineeringEngine(sentiment_provider=sentiment_provider)
    signal_engine = StrategySignalEngine()

    effective_risk = current_settings.max_risk_per_trade

    risk_limits = RiskLimits(
        max_risk_per_trade=effective_risk,
        max_daily_loss=current_settings.max_daily_loss,
        max_positions=current_settings.max_positions,
        max_gross_exposure=current_settings.max_gross_exposure,
        max_position_pct=current_settings.max_position_pct,
        max_drawdown=current_settings.max_drawdown,
    )
    risk_manager = RiskManager(risk_limits, quantity_step=current_settings.paper_quantity_step)

    crypto_intraday = (current_settings.market_data_provider == "binance"
                       and current_settings.research_interval == "15m")
    multi_timeframe_gate = MultiTimeframeGate(
        intervals=current_settings.confirmation_intervals,
        short_window=current_settings.confirmation_short_window,
        long_window=current_settings.confirmation_long_window,
        min_trend_strength=current_settings.confirmation_min_trend_strength,
    )
    backtester = BacktestingEngine(
        signal_engine=signal_engine,
        slippage_bps=current_settings.order_slippage_bps,
        fee_bps=current_settings.fee_bps,
        max_risk_per_trade=effective_risk,
        quantity_step=current_settings.paper_quantity_step,
        periods_per_year=365*86400/RESOLUTIONS[current_settings.research_interval] if current_settings.market_data_provider == 'binance' else 252,
        close_only_exits=current_settings.market_data_provider == "binance",
        hourly_gate=multi_timeframe_gate if crypto_intraday and multi_timeframe_gate.intervals == ["1h"] else None,
        risk_manager=risk_manager if crypto_intraday else None,
    )
    promotion_gate = StrategyPromotionGate(
        PromotionThresholds(
            min_validation_sharpe=current_settings.min_validation_sharpe,
            min_validation_return=current_settings.min_validation_return,
            max_validation_drawdown=current_settings.max_validation_drawdown,
            min_validation_trades=current_settings.min_validation_trades,
            min_validation_profit_factor=current_settings.min_validation_profit_factor,
            min_validation_win_rate=current_settings.min_validation_win_rate,
            allow_payoff_validation=current_settings.allow_payoff_validation,
            min_validation_trade_coverage=current_settings.min_validation_trade_coverage,
            max_validation_return_gap=current_settings.max_validation_return_gap,
            max_validation_sharpe_gap=current_settings.max_validation_sharpe_gap,
        ),
        require_holdout=crypto_intraday,
    )
    evolution_engine = StrategyEvolutionEngine(
        backtester=backtester,
        signal_engine=signal_engine,
        population_size=current_settings.population_size,
        generations=current_settings.generations,
        seed=current_settings.evolution_seed,
        initial_capital=current_settings.starting_capital,
        processes=current_settings.research_processes,
        compute_mode=current_settings.compute_mode,
        promotion_gate=promotion_gate,
        crypto_intraday=crypto_intraday,
    )
    strategy_registry = StrategyRegistryService(diversify_families=crypto_intraday)
    trade_memory = TradeMemoryService(storage)
    market_regime = MarketRegimeDetector(
        trend_threshold=current_settings.regime_trend_threshold,
        high_vol_threshold=current_settings.regime_high_vol_threshold,
        low_vol_threshold=current_settings.regime_low_vol_threshold,
        lookback=current_settings.regime_lookback,
    )
    meta_strategy = MetaStrategySelector()

    paper_broker = PaperBroker(
        portfolio_repository=storage,
        risk_manager=risk_manager,
        starting_capital=current_settings.starting_capital,
        slippage_bps=current_settings.order_slippage_bps,
        fee_bps=current_settings.fee_bps,
    )
    execution_engine = _build_execution_engine(current_settings, paper_broker)

    resolved_symbols = resolve_symbols(
        current_settings.research_symbols,
        current_settings.use_market_universes,
        current_settings.market_universes,
    )
    research_lab = ResearchLab(
        ingestion=ingestion,
        feature_engine=feature_engine,
        evolution_engine=evolution_engine,
        signal_engine=signal_engine,
        execution_engine=execution_engine,
        promotion_gate=promotion_gate,
        strategy_registry_service=strategy_registry,
        market_regime_detector=market_regime,
        meta_strategy_selector=meta_strategy,
        multi_timeframe_gate=multi_timeframe_gate,
        sentiment_adjuster=sentiment_adjuster,
        sentiment_memory_enabled=current_settings.sentiment_memory_enabled,
        sentiment_memory_lookback=current_settings.sentiment_memory_lookback,
        sentiment_memory_min_records=current_settings.sentiment_memory_min_records,
        active_strategy_repository=storage,
        strategy_registry_repository=storage,
        feature_repository=storage,
        report_repository=storage,
        event_log_repository=storage,
        trade_memory_service=trade_memory,
        interval=current_settings.research_interval,
        lookback_bars=current_settings.lookback_bars,
        confirmation_lookback_bars=current_settings.confirmation_lookback_bars,
        default_symbols=resolved_symbols,
    )
    decision_evidence = DecisionEvidence(current_settings.data_root / "decision_evidence",
        horizon=current_settings.decision_evidence_horizon,
        fee_bps=current_settings.fee_bps, slippage_bps=current_settings.order_slippage_bps,
        min_samples=current_settings.decision_evidence_min_samples) if current_settings.decision_evidence_enabled else None
    trading_lab = TradingLab(
        decision_evidence=decision_evidence,
        evidence_learning_enabled=current_settings.decision_evidence_learning_enabled,
        ingestion=ingestion,
        feature_engine=feature_engine,
        signal_engine=signal_engine,
        execution_engine=execution_engine,
        promotion_gate=promotion_gate,
        strategy_registry_service=strategy_registry,
        market_regime_detector=market_regime,
        meta_strategy_selector=meta_strategy,
        multi_timeframe_gate=multi_timeframe_gate,
        sentiment_adjuster=sentiment_adjuster,
        sentiment_memory_enabled=current_settings.sentiment_memory_enabled,
        sentiment_memory_lookback=current_settings.sentiment_memory_lookback,
        sentiment_memory_min_records=current_settings.sentiment_memory_min_records,
        active_strategy_repository=storage,
        strategy_registry_repository=storage,
        feature_repository=storage,
        report_repository=storage,
        event_log_repository=storage,
        trade_memory_service=trade_memory,
        interval=current_settings.trading_interval,
        lookback_bars=current_settings.trading_lookback_bars,
        confirmation_lookback_bars=current_settings.confirmation_lookback_bars,
        default_symbols=resolved_symbols,
        execution_markets=current_settings.execution_markets,
        allow_mock_data=current_settings.allow_mock_data,
        research_max_age_seconds=(current_settings.research_loop_seconds + current_settings.research_cycle_timeout_seconds
                                  if crypto_intraday else None),
    )

    optimizer = PortfolioOptimizer()
    analytics = AnalyticsService(optimizer)
    return ServiceContainer(
        settings=current_settings,
        storage=storage,
        ingestion=ingestion,
        feature_engine=feature_engine,
        signal_engine=signal_engine,
        backtester=backtester,
        evolution_engine=evolution_engine,
        execution_engine=execution_engine,
        promotion_gate=promotion_gate,
        strategy_registry=strategy_registry,
        trade_memory=trade_memory,
        market_regime=market_regime,
        meta_strategy=meta_strategy,
        sentiment_adjuster=sentiment_adjuster,
        research_lab=research_lab,
        trading_lab=trading_lab,
        optimizer=optimizer,
        analytics=analytics,
        decision_evidence=decision_evidence,
    )


def _build_market_provider(provider_name: str):
    if provider_name == "binance":
        return BinanceSpotProvider()
    if provider_name == "yahoo":
        return YahooFinanceProvider()
    return MockMarketDataProvider()


def _build_execution_engine(settings: Settings, paper_broker: PaperBroker) -> ExecutionEngine:
    if settings.execution_mode != ExecutionMode.PAPER.value:
        raise RuntimeError("Only paper execution is supported; live execution is disabled.")
    return PaperExecutionEngine(paper_broker)
