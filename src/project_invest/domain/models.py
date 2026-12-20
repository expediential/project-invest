from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from project_invest.domain.candle_witness import CandleWitness
from project_invest.domain.clock import utc_now as utc_now


class SignalAction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class OrderStatus(str, Enum):
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"


class ExecutionMode(str, Enum):
    PAPER = "paper"
    LIVE = "live"


class StrategyFamily(str, Enum):
    TREND_FOLLOWING = "trend_following"
    MEAN_REVERSION = "mean_reversion"
    BREAKOUT = "breakout"
    BOLLINGER = "bollinger"
    MACD = "macd"
    DONCHIAN = "donchian"
    AROON = "aroon"
    CHAIKIN_MONEY_FLOW = "chaikin_money_flow"
    ROC = "roc"
    CCI = "cci"
    SMA_CROSS = "sma_cross"
    TWO_HORIZON_MOMENTUM = "two_horizon_momentum"


class MarketRegime(str, Enum):
    TRENDING = "trending"
    SIDEWAYS = "sideways"
    HIGH_VOL = "high_vol"
    LOW_VOL = "low_vol"


class StrategyRegistryStatus(str, Enum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    RETIRED = "retired"


class TradeMemoryStatus(str, Enum):
    OPEN = "open"
    CLOSED = "closed"


class TradeMemoryOutcome(str, Enum):
    WIN = "win"
    LOSS = "loss"
    FLAT = "flat"


class RuntimeComponentState(str, Enum):
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    FAILED = "failed"
    STOPPED = "stopped"


class ResearchJobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResearchJob(BaseModel):
    """Durable, paper-safe unit of research work for the local executor."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(default_factory=lambda: uuid4().hex)
    job_type: Literal["research_cycle", "crypto_ingestion", "equity_ingestion", "experiment"] = "research_cycle"
    purpose: str = "On-demand research cycle"
    status: ResearchJobStatus = ResearchJobStatus.QUEUED
    execution_backend: Literal["local", "cosmos"] = "local"
    experiment_config: dict[str, object] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)
    heartbeat_at: datetime | None = None
    progress: float | None = None
    resource_usage: dict[str, float] = Field(default_factory=dict)
    result_reference: str | None = None
    failure_reason: str | None = None
    claimed_by: str | None = None
    attempt_count: int = 0
    cancellation_requested_at: datetime | None = None


class RuntimeComponentStatus(BaseModel):
    """Persisted heartbeat from a worker process, safe to read from the API process."""

    model_config = ConfigDict(extra="forbid")

    component: Literal["research_worker", "trading_worker", "launcher"]
    state: RuntimeComponentState
    updated_at: datetime = Field(default_factory=utc_now)
    heartbeat_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    cycle_started_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    last_cycle_duration_seconds: float | None = None
    process_id: int | None = None
    next_cycle_at: datetime | None = None
    cycle_reason: str | None = None
    restart_count: int = 0


class Candle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    data_source: str = "unknown"
    witness: CandleWitness | None = None


class FeatureRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    timestamp: datetime
    close: float
    sma_5: float | None = None
    sma_20: float | None = None
    ema_12: float | None = None
    ema_26: float | None = None
    rsi_14: float | None = None
    momentum_5: float | None = None
    volatility_10: float | None = None
    volume_zscore_20: float | None = None
    sentiment_score: float | None = None
    news_intensity: float | None = None


class EntryFilter(str, Enum):
    NONE = "none"
    ABOVE_VOLUME = "above_volume"
    EXPANDING_RANGE = "expanding_range"
    CONTRACTING_RANGE = "contracting_range"
    UPPER_CLOSE = "upper_close"
    POSITIVE_CLOSE = "positive_close"
    AFTER_DECLINE = "after_decline"
    RANGE_BOUND = "range_bound"


class StrategyGenome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(default_factory=lambda: f"strat-{uuid4().hex[:10]}")
    family: StrategyFamily = StrategyFamily.TREND_FOLLOWING
    entry_filter: EntryFilter = EntryFilter.NONE
    midpoint_exit: bool = False
    short_window: int = 8
    long_window: int = 21
    momentum_threshold: float = 0.01
    mean_reversion_threshold: float = 0.015
    rsi_entry_threshold: float = 35.0
    rsi_exit_threshold: float = 55.0
    breakout_lookback: int = 20
    breakout_buffer: float = 0.003
    volume_confirmation: float = 1.1
    stop_loss_pct: float = 0.02
    take_profit_pct: float = 0.05
    risk_fraction: float = 0.1


class TradeSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    action: SignalAction
    confidence: float
    reason: str
    strategy_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    candle_at: datetime | None = None
    candle_source: str | None = None
    candle_interval: str | None = None
    candle_witness: CandleWitness | None = None


class BacktestTrade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    strategy_id: str
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    quantity: float
    pnl: float
    return_pct: float
    cutoff_exit: bool = False
    entry_notional: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    before_costs: float | None = Field(default=None, allow_inf_nan=False)


class RuleExitStats(BaseModel):
    """After-cost outcomes from actual strategy, stop and target exits only."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    trades: int = Field(ge=0)
    wins: int = Field(ge=0)
    gross_profit: float = Field(ge=0)
    gross_loss: float = Field(ge=0)
    largest_win: float = Field(ge=0)
    initial_capital: float = Field(gt=0)
    entry_notional: float | None = Field(default=None, ge=0)
    before_costs: float | None = None

    @property
    def margin_bps(self) -> float | None:
        return self.pnl * 10000 / self.entry_notional if self.entry_notional else None

    @property
    def cost_drag(self) -> float | None:
        if self.before_costs is None:
            return None
        return round(self.before_costs - self.pnl, 4)

    @property
    def pnl(self) -> float:
        return round(self.gross_profit - self.gross_loss, 4)

    @property
    def total_return(self) -> float:
        return self.pnl / self.initial_capital

    @property
    def win_rate(self) -> float:
        return self.wins / self.trades if self.trades else 0.0

    @property
    def profit_factor(self) -> float | None:
        if self.gross_loss:
            return self.gross_profit / self.gross_loss
        return None if self.gross_profit else 0.0


class BacktestMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_return: float
    sharpe_ratio: float
    max_drawdown: float
    win_rate: float
    profit_factor: float | None
    gross_profit: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    largest_win: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    gross_loss: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    trades: int
    final_equity: float
    rule_exits: RuleExitStats | None = None

    @model_validator(mode="after")
    def validate_lossless_profit_factor(self):
        if self.profit_factor is None and not (
            self.trades > 0 and self.gross_profit is not None and self.gross_profit > 0 and self.gross_loss == 0
        ):
            raise ValueError("An undefined profit factor requires observed gains and zero gross loss")
        return self


class BacktestResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    genome: StrategyGenome
    metrics: BacktestMetrics
    trades: list[BacktestTrade] = Field(default_factory=list)


class StrategyEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    genome: StrategyGenome
    metrics: BacktestMetrics | None
    validation_metrics: BacktestMetrics | None = None
    holdout_metrics: BacktestMetrics | None = None
    robustness_score: float = 0.0
    score: float


class EvolutionReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    population_size: int
    generations: int
    champion: StrategyEvaluation
    leaderboard: list[StrategyEvaluation] = Field(default_factory=list)
    family_finalists: list[StrategyEvaluation] = Field(default_factory=list)
    promotion_finalists: list[StrategyEvaluation] = Field(default_factory=list)
    catalog_trials: list[StrategyEvaluation] = Field(default_factory=list)
    regime_trials: list[StrategyEvaluation] = Field(default_factory=list)
    latest_signal: TradeSignal
    market_regime: MarketRegime | None = None
    meta_selected: StrategyEvaluation | None = None
    meta_reason: str | None = None

    def selection_candidates(self) -> list[StrategyEvaluation]:
        by_id = {}
        for evaluation in (self.champion, *self.leaderboard, *self.family_finalists,
                           *self.catalog_trials, *self.regime_trials, *self.promotion_finalists):
            by_id.setdefault(evaluation.genome.strategy_id, evaluation)
        return list(by_id.values())

    @model_validator(mode="after")
    def read_legacy_bootstrap(self):
        # Before research existed, paper reports stored an all-zero backtest.
        if (self.population_size == 0 and self.generations == 0 and not self.leaderboard
                and self.champion.genome.strategy_id == f"strat-bootstrap-{self.symbol}"):
            self.champion.metrics = None
            self.champion.validation_metrics = None
        return self


class Position(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    quantity: float
    entry_genome: StrategyGenome | None = None
    average_price: float
    opened_at: datetime
    last_price: float
    strategy_id: str
    entry_fee_paid: float = 0.0
    last_price_at: datetime | None = None

    @property
    def cost_basis(self) -> float:
        return round(self.quantity * self.average_price + self.entry_fee_paid, 4)


class PortfolioSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: datetime
    starting_capital: float
    cash: float
    realized_pnl: float = 0.0
    daily_pnl: float | None = None
    open_exposure: float = 0.0
    total_equity: float
    positions: dict[str, Position] = Field(default_factory=dict)

    @classmethod
    def bootstrap(cls, starting_capital: float) -> "PortfolioSnapshot":
        return cls(
            as_of=utc_now(),
            starting_capital=starting_capital,
            cash=starting_capital,
            total_equity=starting_capital,
        )


class PortfolioHistorySnapshot(BaseModel):
    """Immutable accounting point captured when the persisted portfolio changes."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    schema_version: int = 1
    snapshot_id: str = Field(min_length=1)
    captured_at: AwareDatetime
    as_of: datetime
    starting_capital: float
    cash: float
    realized_pnl: float
    open_exposure: float
    total_equity: float
    position_count: int

    @classmethod
    def from_portfolio(cls, portfolio: PortfolioSnapshot) -> "PortfolioHistorySnapshot":
        return cls(
            snapshot_id=f"portfolio-{uuid4().hex}",
            captured_at=utc_now(),
            as_of=portfolio.as_of,
            starting_capital=portfolio.starting_capital,
            cash=portfolio.cash,
            realized_pnl=portfolio.realized_pnl,
            open_exposure=portfolio.open_exposure,
            total_equity=portfolio.total_equity,
            position_count=len(portfolio.positions),
        )


class RiskLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_risk_per_trade: float
    max_daily_loss: float
    max_positions: int
    max_gross_exposure: float
    max_position_pct: float
    max_drawdown: float


class RiskDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool
    allowed_quantity: float
    reason: str


class ExecutionOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_id: str = Field(default_factory=lambda: f"order-{uuid4().hex[:10]}")
    mode: ExecutionMode
    symbol: str
    action: SignalAction
    status: OrderStatus
    quantity: float
    requested_price: float
    fill_price: float | None = None
    fee_paid: float
    realized_pnl: float = 0.0
    note: str
    strategy_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    candle_at: datetime | None = None
    candle_source: str | None = None
    candle_interval: str | None = None
    candle_witness: CandleWitness | None = None
    strategy_family: StrategyFamily | None = None

    @model_validator(mode="after")
    def check_fill_price(self):
        # Older skipped and rejected records copied the requested market price.
        if self.status != OrderStatus.FILLED:
            self.fill_price = None
        elif self.fill_price is None:
            raise ValueError("Filled orders require a fill price")
        return self


class ResearchEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: f"event-{uuid4().hex[:10]}")
    timestamp: datetime = Field(default_factory=utc_now)
    symbol: str
    strategy_id: str
    regime: MarketRegime | None = None
    strategy_family: StrategyFamily | None = None
    meta_reason: str | None = None
    timeframe_alignment: list[dict[str, object]] | None = None
    signal_action: SignalAction
    signal_confidence: float
    signal_reason: str
    order_action: SignalAction
    order_status: OrderStatus
    order_note: str | None = None
    price: float
    realized_pnl: float = 0.0
    rsi_14: float | None = None
    momentum_5: float | None = None
    volatility_10: float | None = None
    sma_20: float | None = None
    ema_12: float | None = None
    sentiment_score: float | None = None
    news_intensity: float | None = None


class TradeMemoryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(default_factory=lambda: f"memory-{uuid4().hex[:10]}")
    symbol: str
    market: str | None = None
    strategy_id: str
    strategy_family: StrategyFamily | None = None
    entry_trade_id: str
    exit_trade_id: str | None = None
    status: TradeMemoryStatus = TradeMemoryStatus.OPEN
    outcome: TradeMemoryOutcome | None = None
    opened_at: datetime
    closed_at: datetime | None = None
    holding_minutes: float | None = None
    quantity: float
    entry_price: float
    exit_price: float | None = None
    entry_fee: float = 0.0
    exit_fee: float = 0.0
    realized_pnl: float = 0.0
    return_pct: float | None = None
    success_label: int | None = None
    entry_confidence: float | None = None
    close_confidence: float | None = None
    entry_reason: str | None = None
    close_reason: str | None = None
    entry_note: str | None = None
    close_note: str | None = None
    entry_regime: MarketRegime | None = None
    close_regime: MarketRegime | None = None
    meta_reason: str | None = None
    timeframe_alignment: list[dict[str, object]] | None = None
    rsi_14: float | None = None
    momentum_5: float | None = None
    volatility_10: float | None = None
    sma_20: float | None = None
    ema_12: float | None = None
    sentiment_score: float | None = None
    news_intensity: float | None = None


class StrategyRegistryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    genome: StrategyGenome
    status: StrategyRegistryStatus = StrategyRegistryStatus.CANDIDATE
    last_score: float = 0.0
    last_validation_sharpe: float = 0.0
    last_validation_return: float = 0.0
    last_signal_action: SignalAction | None = None
    last_order_status: OrderStatus | None = None
    last_seen_at: datetime = Field(default_factory=utc_now)
    last_order_at: datetime | None = None
    times_selected: int = 0
    paper_entry_count: int = 0
    paper_exit_count: int = 0
    win_count: int = 0
    loss_count: int = 0
    cumulative_realized_pnl: float = 0.0
    stale_cycles: int = 0


class SymbolResearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    candles_collected: int
    feature_rows: int
    executed_strategy_id: str | None = None
    evolution: EvolutionReport
    latest_order: ExecutionOrder


class CatalogObservation(BaseModel):
    promotion_approved: bool | None = None
    promotion_reason: str | None = None
    checked_at: datetime
    last_input_candle: datetime
    source: str
    interval: str
    validation_return: float | None
    validation_trades: int | None


class ResearchCycleReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_id: UUID | None = None
    research_snapshot_id: UUID | None = None
    started_at: datetime
    finished_at: datetime
    provider: str
    interval: str
    symbols: list[str]
    results: list[SymbolResearchResult]
    portfolio: PortfolioSnapshot
    filled_candles: dict[str, datetime] = Field(default_factory=dict)
    symbol_data_errors: dict[str, str] = Field(default_factory=dict)
    catalog_rounds: dict[str, int] = Field(default_factory=dict)
    catalog_observations: dict[str, dict[str, CatalogObservation]] = Field(default_factory=dict)
    decision_evidence_error: str | None = None

    def assign_archive_id(self) -> UUID:
        if self.report_id is None:
            self.report_id = uuid4()
        return self.report_id
