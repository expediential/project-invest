from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from project_invest.domain.models import SignalAction, StrategyEvaluation, TradeSignal


@dataclass(frozen=True)
class PromotionThresholds:
    min_validation_sharpe: float
    min_validation_return: float
    max_validation_drawdown: float
    min_validation_trades: int
    min_validation_profit_factor: float
    min_validation_win_rate: float
    min_validation_trade_coverage: float
    max_validation_return_gap: float
    max_validation_sharpe_gap: float
    allow_payoff_validation: bool = True


@dataclass(frozen=True)
class PromotionAssessment:
    approved: bool
    hard_failure: bool
    reason: str


class StrategyPromotionGate:
    def __init__(self, thresholds: PromotionThresholds, *, require_holdout: bool = False) -> None:
        self.thresholds = thresholds
        self.require_holdout = require_holdout

    def assess(self, evaluation: StrategyEvaluation) -> PromotionAssessment:
        decision = self.assess_validation(evaluation)
        if not decision.approved or not self.require_holdout:
            return decision
        recent = evaluation.holdout_metrics
        if recent is None:
            return PromotionAssessment(False, True, "Missing recent holdout. Waiting for a new research cycle.")
        if recent.trades < 1 or any(v is not None and not isfinite(v) for _, v in recent):
            return PromotionAssessment(False, True, "No valid closed-trade evidence in the recent holdout.")
        if recent.total_return <= 0:
            return PromotionAssessment(False, True, f"Recent holdout returned {recent.total_return:.3%} after costs.")
        if recent.max_drawdown > self.thresholds.max_validation_drawdown:
            return PromotionAssessment(False, True, "Recent holdout exceeded the drawdown limit.")
        return decision

    def assess_validation(self, evaluation: StrategyEvaluation) -> PromotionAssessment:
        """Decide eligibility for the final check without consulting later prices."""
        metrics = evaluation.validation_metrics
        if metrics is None or evaluation.metrics is None:
            return PromotionAssessment(False, True, "Walk-forward validation is missing. Run a new research cycle.")
        # NaN passes both upper and lower threshold checks. Optional evidence
        # such as a lossless sample's undefined profit factor can still be None.
        for period, evidence in (("Development", evaluation.metrics), ("Validation", metrics)):
            for field, value in evidence:
                if value is not None and not isfinite(value):
                    return PromotionAssessment(False, True, f"{period} metric {field} is non-finite.")
        if metrics.trades == 0:
            return PromotionAssessment(False, True, "No trades closed during walk-forward validation.")
        full_metrics = evaluation.metrics
        soft_reason: str | None = None

        if metrics.trades < self.thresholds.min_validation_trades:
            soft_reason = f"Validation closed {metrics.trades} trades. Paper entry requires {self.thresholds.min_validation_trades}."
        # For asymmetric payoffs, require net gains to survive removal of the best trade.
        below_win_rate = metrics.win_rate < self.thresholds.min_validation_win_rate
        payoff_qualified = (
            below_win_rate and self.thresholds.allow_payoff_validation
            and metrics.trades >= max(20, self.thresholds.min_validation_trades)
            and metrics.total_return > 0 and metrics.sharpe_ratio > 0
            and metrics.gross_profit is not None and metrics.gross_loss is not None
            and metrics.largest_win is not None and metrics.largest_win > 0
            and metrics.gross_profit - metrics.largest_win > metrics.gross_loss
        )
        if below_win_rate and not payoff_qualified:
            reason = f"Validation win rate {metrics.win_rate:.2%} is below the required {self.thresholds.min_validation_win_rate:.2%}."
            hard_failure = metrics.win_rate < max(0.15, self.thresholds.min_validation_win_rate - 0.12)
            if hard_failure:
                return PromotionAssessment(
                    approved=False,
                    hard_failure=True,
                    reason=reason,
                )
            soft_reason = soft_reason or reason
        if metrics.sharpe_ratio < self.thresholds.min_validation_sharpe:
            reason = f"Validation Sharpe ratio {metrics.sharpe_ratio:.4g} is below the required {self.thresholds.min_validation_sharpe:.4g}."
            hard_failure = metrics.sharpe_ratio < (self.thresholds.min_validation_sharpe - 0.4)
            if hard_failure:
                return PromotionAssessment(
                    approved=False,
                    hard_failure=True,
                    reason=reason,
                )
            soft_reason = soft_reason or reason
        if metrics.total_return < self.thresholds.min_validation_return:
            reason = f"Validation return {metrics.total_return:.3%} is below the required {self.thresholds.min_validation_return:.3%}."
            hard_failure = metrics.total_return < (self.thresholds.min_validation_return - 0.015)
            if hard_failure:
                return PromotionAssessment(
                    approved=False,
                    hard_failure=True,
                    reason=reason,
                )
            soft_reason = soft_reason or reason
        if metrics.profit_factor is not None and metrics.profit_factor < self.thresholds.min_validation_profit_factor:
            reason = f"Validation profit factor {metrics.profit_factor:.4g} is below the required {self.thresholds.min_validation_profit_factor:.4g}."
            hard_failure = metrics.profit_factor < max(0.3, self.thresholds.min_validation_profit_factor - 0.25)
            if hard_failure:
                return PromotionAssessment(
                    approved=False,
                    hard_failure=True,
                    reason=reason,
                )
            soft_reason = soft_reason or reason
        if metrics.max_drawdown > self.thresholds.max_validation_drawdown:
            return PromotionAssessment(
                approved=False,
                hard_failure=True,
                reason=f"Validation drawdown {metrics.max_drawdown:.2%} exceeds the limit of {self.thresholds.max_validation_drawdown:.2%}.",
            )
        coverage = metrics.trades / max(full_metrics.trades, 1)
        if coverage < self.thresholds.min_validation_trade_coverage:
            soft_reason = soft_reason or "Validation trade coverage is too low compared to the full backtest."
        return_gap = abs(full_metrics.total_return - metrics.total_return)
        if return_gap > self.thresholds.max_validation_return_gap:
            soft_reason = soft_reason or "Validation return diverges too far from the full backtest."
        sharpe_gap = abs(full_metrics.sharpe_ratio - metrics.sharpe_ratio)
        if sharpe_gap > self.thresholds.max_validation_sharpe_gap:
            soft_reason = soft_reason or "Validation Sharpe diverges too far from the full backtest."
        if soft_reason is not None:
            return PromotionAssessment(
                approved=False,
                hard_failure=False,
                reason=soft_reason,
            )
        reason = "Promoted for paper trading."
        if payoff_qualified:
            reason = f"Paper entry approved at {metrics.win_rate:.2%} wins. Closed validation trades stayed profitable after excluding the largest win."
        return PromotionAssessment(approved=True, hard_failure=False, reason=reason)

    def apply(self, evaluation: StrategyEvaluation, signal: TradeSignal) -> TradeSignal:
        if signal.action != SignalAction.BUY:
            return signal

        assessment = self.assess(evaluation)
        if assessment.approved:
            return signal

        return signal.model_copy(
            update={
                "action": SignalAction.HOLD,
                "confidence": 0.0,
                "reason": f"Paper-trading gate blocked entry: {assessment.reason}",
            }
        )
