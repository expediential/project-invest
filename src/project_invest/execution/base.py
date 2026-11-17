from __future__ import annotations

from typing import Protocol

from project_invest.domain.models import ExecutionMode, ExecutionOrder, PortfolioSnapshot, StrategyGenome, TradeSignal


class ExecutionEngine(Protocol):
    mode: ExecutionMode

    def recover(self) -> None:
        """Recover a committed paper fill before making another decision."""

    def execute(self, signal: TradeSignal, market_price: float, genome: StrategyGenome) -> ExecutionOrder:
        """Execute or simulate the order."""

    def get_portfolio(self, market_prices: dict[str, float] | None = None) -> PortfolioSnapshot:
        """Return the latest portfolio snapshot for the active mode."""

    def record_portfolio(self, portfolio: PortfolioSnapshot) -> None:
        """Persist the completed paper cycle's marked portfolio, including HOLD cycles."""

