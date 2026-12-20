from __future__ import annotations

from project_invest.domain.models import PortfolioSnapshot, RiskDecision, RiskLimits, StrategyGenome
from project_invest.domain.quantity import floor_quantity


class RiskManager:
    def __init__(self, limits: RiskLimits, quantity_step: float = 1) -> None:
        self.limits = limits
        self.quantity_step = quantity_step

    def entry_quantity(self, cash: float, equity: float, exposure: float, price: float,
                       genome: StrategyGenome, confidence: float) -> float:
        desired = self.desired_quantity(cash, price, genome, confidence)
        return self._cap_quantity(equity, exposure, price, genome, desired)

    def desired_quantity(self, cash, price, genome, confidence):
        return floor_quantity(cash * max(genome.risk_fraction, .02) * max(confidence, .25) / price,
                              self.quantity_step)

    def _cap_quantity(self, equity, exposure, price, genome, desired):
        per_unit = price * max(genome.stop_loss_pct, .005)
        remaining = max(0., equity * self.limits.max_gross_exposure - exposure)
        return min(desired,
                   floor_quantity(equity * self.limits.max_risk_per_trade / per_unit, self.quantity_step),
                   floor_quantity(remaining / price, self.quantity_step),
                   floor_quantity(equity * self.limits.max_position_pct / price, self.quantity_step))

    def loss_veto(self, starting_capital: float, equity: float, daily_pnl: float | None) -> str | None:
        if daily_pnl is not None and daily_pnl <= -starting_capital * self.limits.max_daily_loss:
            return "Daily loss limit breached."
        if equity <= starting_capital * (1 - self.limits.max_drawdown):
            return "Max drawdown limit breached."
        return None

    def evaluate_entry(
        self,
        symbol: str,
        portfolio: PortfolioSnapshot,
        price: float,
        desired_quantity: float,
        genome: StrategyGenome,
    ) -> RiskDecision:
        if desired_quantity <= 0:
            return RiskDecision(approved=False, allowed_quantity=0, reason="Desired quantity is zero.")

        if symbol in portfolio.positions:
            return RiskDecision(approved=False, allowed_quantity=0, reason="Position already exists for the symbol.")

        if len(portfolio.positions) >= self.limits.max_positions:
            return RiskDecision(approved=False, allowed_quantity=0, reason="Max positions limit reached.")

        veto = self.loss_veto(portfolio.starting_capital, portfolio.total_equity, portfolio.daily_pnl)
        if veto:
            return RiskDecision(approved=False, allowed_quantity=0, reason=veto)

        allowed_quantity = self._cap_quantity(portfolio.total_equity, portfolio.open_exposure, price,
                                              genome, desired_quantity) if price > 0 else 0
        if allowed_quantity <= 0:
            return RiskDecision(approved=False, allowed_quantity=0, reason="Risk rules allow no additional exposure.")

        if allowed_quantity < desired_quantity:
            return RiskDecision(
                approved=True,
                allowed_quantity=allowed_quantity,
                reason="Order size reduced by risk controls.",
            )

        return RiskDecision(approved=True, allowed_quantity=allowed_quantity, reason="Approved.")
