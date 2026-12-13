from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Project Invest"
    base_currency: str = "INR"
    environment: Literal["development", "test", "production"] = "development"
    execution_mode: Literal["paper"] = "paper"
    market_data_provider: Literal["yahoo", "mock", "binance"] = "yahoo"
    market_quote_refresh_seconds: int = Field(default=10, ge=5, le=300)
    market_quote_max_symbols: int = Field(default=12, ge=1, le=50)
    decision_evidence_enabled: bool = True
    decision_evidence_learning_enabled: bool = True
    decision_evidence_horizon: int = Field(default=6, ge=1, le=48)
    decision_evidence_min_samples: int = Field(default=8, ge=4, le=200)
    paper_quantity_step: float = Field(default=1, gt=0, le=1)
    research_processes: int = Field(default=1, ge=1, le=256)
    compute_mode: Literal["cpu", "full-cpu", "cuda"] = "cpu"
    remote_auth_required: bool = False
    allow_mock_data: bool = False
    allow_mock_fallback: bool = False
    api_auth_token: SecretStr | None = None
    storage_backend: str = "local"
    research_symbols: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["RELIANCE.NS", "TCS.NS", "INFY.NS"]
    )
    symbol_groups: Annotated[list[list[str]], NoDecode] = Field(default_factory=list)
    symbol_group_size: int = 0
    use_market_universes: bool = True
    market_universes: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["NSE"])
    execution_markets: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["NSE"])
    research_interval: str = "1d"
    lookback_bars: int = Field(default=365, gt=0)
    trading_interval: str = "5m"
    trading_lookback_bars: int = Field(default=240, gt=0)
    confirmation_intervals: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["30m", "1h"])
    confirmation_lookback_bars: int = Field(default=240, gt=0)
    confirmation_short_window: int = 10
    confirmation_long_window: int = 30
    confirmation_min_trend_strength: float = 0.0016
    research_loop_enabled: bool = False
    research_loop_seconds: int = 21600
    trading_loop_enabled: bool = False
    trading_loop_seconds: int = 900
    worker_stale_seconds: int = Field(default=120, ge=60)
    research_cycle_timeout_seconds: int = Field(default=7200, ge=60)
    trading_cycle_timeout_seconds: int = Field(default=600, ge=60)
    live_loop_enabled: bool = False
    live_loop_seconds: int = 300
    runtime_monitor_enabled: bool = True
    runtime_monitor_interval_seconds: int = 5
    runtime_monitor_history_size: int = 120
    job_executor_enabled: bool = True
    job_executor_poll_seconds: int = 2
    local_lite_concurrency: int = 1
    local_lite_job_timeout_seconds: int = Field(default=1800, gt=0)
    local_lite_cpu_threshold_percent: float = 85.0
    local_lite_memory_threshold_percent: float = 85.0

    starting_capital: float = Field(default=100000.0, gt=0)
    max_risk_per_trade: float = 0.01
    live_max_risk_per_trade: float = 0.005
    max_daily_loss: float = Field(default=0.03, ge=0, le=1)
    max_positions: int = 12
    max_gross_exposure: float = 0.4
    max_position_pct: float = 0.08
    max_drawdown: float = Field(default=0.15, ge=0, le=1)

    order_slippage_bps: float = 8.0
    fee_bps: float = 3.0

    population_size: int = 40
    generations: int = 12
    evolution_seed: int = 42
    min_validation_sharpe: float = 0.0
    min_validation_return: float = 0.0
    max_validation_drawdown: float = Field(default=0.2, ge=0, le=1)
    min_validation_trades: int = 20
    min_validation_profit_factor: float = 1.0
    allow_payoff_validation: bool = True
    min_validation_win_rate: float = Field(default=0.5, ge=0, le=1)
    min_validation_trade_coverage: float = 0.05
    max_validation_return_gap: float = 0.15
    max_validation_sharpe_gap: float = 3.0

    regime_trend_threshold: float = 0.012
    regime_high_vol_threshold: float = 0.02
    regime_low_vol_threshold: float = 0.004
    regime_lookback: int = 80

    data_root: Path = Path("runtime/data_lake")
    postgres_dsn: str | None = None
    postgres_schema: str = "project_invest"
    redis_url: str | None = None
    redis_key_prefix: str = "project_invest"
    redis_default_ttl_seconds: int | None = 900
    storage_cache_enabled: bool = False

    sentiment_provider: str = "neutral"
    sentiment_data_root: Path = Path("runtime/sentiment")
    sentiment_min_intensity: float = 0.2
    sentiment_confidence_boost: float = 0.16
    sentiment_confidence_penalty: float = 0.24
    sentiment_reversal_block_threshold: float = 0.42
    sentiment_memory_enabled: bool = True
    sentiment_memory_lookback: int = Field(default=500, gt=0)
    sentiment_memory_min_records: int = Field(default=4, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="PROJECT_INVEST_",
        extra="ignore",
        allow_inf_nan=False,
    )

    @field_validator("research_symbols", mode="before")
    @classmethod
    def parse_symbols(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return ["RELIANCE.NS", "TCS.NS", "INFY.NS"]

    @field_validator("symbol_groups", mode="before")
    @classmethod
    def parse_symbol_groups(cls, value: str | list[list[str]] | None) -> list[list[str]]:
        if value is None:
            return []
        if isinstance(value, list):
            return [group for group in value if group]
        if isinstance(value, str):
            groups = []
            for raw_group in value.split("|"):
                symbols = [item.strip() for item in raw_group.split(",") if item.strip()]
                if symbols:
                    groups.append(symbols)
            return groups
        return []

    @field_validator("market_universes", mode="before")
    @classmethod
    def parse_market_universes(cls, value: str | list[str] | None) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [item.strip().upper() for item in value if isinstance(item, str) and item.strip()]
        if isinstance(value, str):
            return [item.strip().upper() for item in value.split(",") if item.strip()]
        return []

    @field_validator("execution_markets", mode="before")
    @classmethod
    def parse_execution_markets(cls, value: str | list[str] | None) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [item.strip().upper() for item in value if isinstance(item, str) and item.strip()]
        if isinstance(value, str):
            return [item.strip().upper() for item in value.split(",") if item.strip()]
        return []

    @field_validator("confirmation_intervals", mode="before")
    @classmethod
    def parse_confirmation_intervals(cls, value: str | list[str] | None) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [item.strip() for item in value if isinstance(item, str) and item.strip()]
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return []

    @field_validator("execution_mode", "market_data_provider", "environment", mode="before")
    @classmethod
    def normalize_enum_value(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("storage_backend", mode="before")
    @classmethod
    def parse_storage_backend(cls, value: str) -> str:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"local", "postgres"}:
                return normalized
        raise ValueError("storage_backend must be local or postgres")

    @field_validator("base_currency", mode="before")
    @classmethod
    def normalize_base_currency(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("base_currency must be a three-letter ISO currency code.")
        normalized = value.strip().upper()
        if normalized != "USDT" and (len(normalized) != 3 or not normalized.isascii() or not normalized.isalpha()):
            raise ValueError("base_currency must be a three-letter ISO currency code.")
        return normalized

    @field_validator("sentiment_provider", mode="before")
    @classmethod
    def parse_sentiment_provider(cls, value: str) -> str:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"neutral", "local"}:
                return normalized
        return "neutral"

    @model_validator(mode="after")
    def validate_safe_operation(self) -> "Settings":
        if self.market_data_provider == "binance":
            if self.use_market_universes or any(not pair.endswith('/' + self.base_currency) for pair in self.research_symbols):
                raise ValueError("Binance paper mode requires explicit pairs in the portfolio quote currency; use the crypto launch profile.")
        if self.remote_auth_required and not self.api_auth_token:
            raise ValueError("Remote mode requires an operational token")
        if self.execution_mode != "paper":
            raise ValueError("Only paper execution is supported; live execution is disabled.")
        if self.allow_mock_fallback:
            raise ValueError("Mock-data fallback is disabled. Use an explicit development/test mock provider instead.")
        if self.market_data_provider == "mock" and (
            self.environment not in {"development", "test"} or not self.allow_mock_data
        ):
            raise ValueError(
                "Mock market data requires PROJECT_INVEST_ENVIRONMENT=development or test "
                "and PROJECT_INVEST_ALLOW_MOCK_DATA=true."
            )
        if any((self.research_loop_enabled, self.trading_loop_enabled, self.live_loop_enabled)):
            raise ValueError(
                "Embedded API loops are disabled. Run exactly one standalone research or trading worker."
            )
        if self.max_risk_per_trade <= 0 or self.max_risk_per_trade > 1:
            raise ValueError("max_risk_per_trade must be greater than 0 and no more than 1.")
        if not (0 <= self.order_slippage_bps < 10000 and 0 <= self.fee_bps < 10000):
            raise ValueError("Execution fees and slippage must be in [0, 10000) basis points.")
        if not 0 < self.confirmation_short_window < self.confirmation_long_window:
            raise ValueError("Confirmation windows must be positive with the short window below the long window.")
        if not 0 <= self.regime_low_vol_threshold < self.regime_high_vol_threshold:
            raise ValueError("Regime volatility bands must be nonnegative and strictly ordered.")
        if self.local_lite_concurrency != 1:
            raise ValueError("LOCAL-LITE supports exactly one local research job at a time.")
        if self.runtime_monitor_interval_seconds < 2 or self.job_executor_poll_seconds < 1:
            raise ValueError("Runtime monitor and job executor intervals must be positive and bounded.")
        return self


settings = Settings()
