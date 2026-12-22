from __future__ import annotations

import pytest

from project_invest.domain.models import (
    BacktestMetrics,
    RuleExitStats,
    SignalAction,
    StrategyEvaluation,
    StrategyGenome,
    TradeSignal,
)
from project_invest.services.strategy_promotion import PromotionThresholds, StrategyPromotionGate


def make_evaluation(
    *,
    validation_sharpe: float,
    validation_return: float,
    validation_drawdown: float,
    validation_trades: int,
    validation_win_rate: float = 0.5,
) -> StrategyEvaluation:
    genome = StrategyGenome()
    full_metrics = BacktestMetrics(
        total_return=0.01,
        sharpe_ratio=1.0,
        max_drawdown=0.02,
        win_rate=0.6,
        profit_factor=1.4,
        trades=6,
        final_equity=101000.0,
    )
    validation_metrics = BacktestMetrics(
        total_return=validation_return,
        sharpe_ratio=validation_sharpe,
        max_drawdown=validation_drawdown,
        win_rate=validation_win_rate,
        profit_factor=1.2,
        trades=validation_trades,
        rule_exits=RuleExitStats(trades=validation_trades, wins=int(validation_trades*validation_win_rate),
                                 gross_profit=200, gross_loss=100, largest_win=20, initial_capital=10000),
        final_equity=100500.0,
    )
    return StrategyEvaluation(
        genome=genome,
        metrics=full_metrics,
        validation_metrics=validation_metrics,
        robustness_score=0.2,
        score=1.0,
    )


def make_buy_signal() -> TradeSignal:
    return TradeSignal(
        symbol="INFY.NS",
        action=SignalAction.BUY,
        confidence=0.65,
        reason="Candidate entry",
        strategy_id="strat-test",
    )


def test_payoff_entry_requires_observed_repeatable_net_gains_and_all_other_checks():
    from dataclasses import replace

    thresholds = PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6)
    gate = StrategyPromotionGate(thresholds)
    evaluation = make_evaluation(validation_sharpe=1, validation_return=.01,
                                 validation_drawdown=.02, validation_trades=30, validation_win_rate=.4)
    def assess(**changes):
        metrics = evaluation.validation_metrics.model_copy(update={
            "gross_profit": 180, "gross_loss": 100, "largest_win": 50, "profit_factor": 1.8, **changes})
        return gate.assess(evaluation.model_copy(update={"validation_metrics": metrics}))

    assert assess().approved
    assert "largest win" in assess().reason
    for changes in ({"largest_win": 80}, {"largest_win": None}, {"gross_profit": None},
                    {"trades": 19}, {"total_return": 0}, {"max_drawdown": .2}, {"sharpe_ratio": -1}):
        assert not assess(**changes).approved
    gate = StrategyPromotionGate(replace(thresholds, allow_payoff_validation=False))
    assert not assess().approved


def test_cutoff_sales_cannot_rescue_losses_or_supply_validation_evidence():
    gate = StrategyPromotionGate(PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6), require_holdout=True)
    candidate = make_evaluation(validation_sharpe=1, validation_return=.01,
                                validation_drawdown=.02, validation_trades=21)
    good = candidate.validation_metrics
    candidate.holdout_metrics = good
    assert gate.assess(candidate).approved
    for changes in ({"trades":19}, {"gross_profit":90}, {"gross_profit":105},
                    {"wins":7, "largest_win":110}, {"gross_loss":float("nan")}):
        candidate.validation_metrics = good.model_copy(update={"rule_exits":good.rule_exits.model_copy(update=changes)})
        assert not gate.assess(candidate).approved
    candidate.validation_metrics = good
    for exits in (None, good.rule_exits.model_copy(update={"gross_loss":210}),
                  good.rule_exits.model_copy(update={"gross_loss":200})):
        candidate.holdout_metrics = good.model_copy(update={"rule_exits":exits})
        assert not gate.assess(candidate).approved
        assert gate.apply(candidate, make_buy_signal()).action == SignalAction.HOLD
    candidate.holdout_metrics = good.model_copy(update={"total_return":-.01})
    assert not gate.assess(candidate).approved
    legacy = BacktestMetrics.model_validate(good.model_dump(exclude={"rule_exits"}))
    candidate.validation_metrics = legacy
    assert not gate.assess_validation(candidate).approved


@pytest.mark.parametrize("period", ["validation_metrics", "holdout_metrics"])
@pytest.mark.parametrize("changes", [
    {"largest_win": 100}, {"largest_win": 140}, {"largest_win": 99.99999},
    {"largest_win": 0}, {"largest_win": 1}, {"wins": 31}, {"wins": 30},
    {"wins": 1, "largest_win": 200},
])
def test_crypto_gate_requires_repeatable_profit_on_real_exits(period, changes):
    from project_invest.services.strategy_promotion import largest_win_dependent

    gate = StrategyPromotionGate(PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6), require_holdout=True)
    candidate = make_evaluation(validation_sharpe=1, validation_return=.01, validation_drawdown=.02,
                                validation_trades=30, validation_win_rate=.7)
    good = candidate.validation_metrics
    candidate.holdout_metrics = good
    assert gate.assess(candidate).approved
    updated = good.model_copy(update={"rule_exits":good.rule_exits.model_copy(update=changes)})
    setattr(candidate, period, updated)
    assert gate.assess_validation(candidate).approved == (period == "holdout_metrics")
    assert not gate.assess(candidate).approved
    assert gate.apply(candidate, make_buy_signal()).action == SignalAction.HOLD
    sell = make_buy_signal().model_copy(update={"action":SignalAction.SELL})
    assert gate.apply(candidate, sell) is sell
    if changes.get("largest_win") == 140:
        assert largest_win_dependent(updated) and "largest win" in gate.assess(candidate).reason


def test_removing_winner_preserves_validation_sample_floor():
    gate = StrategyPromotionGate(PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6), require_holdout=True)
    candidate = make_evaluation(validation_sharpe=1, validation_return=.01, validation_drawdown=.02,
                                validation_trades=20, validation_win_rate=.7)
    assert not gate.assess_validation(candidate).approved
    assert "20 rule exits remaining" in gate.assess_validation(candidate).reason


def test_recent_holdout_can_only_veto_a_validated_entry():
    thresholds = PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6)
    gate = StrategyPromotionGate(thresholds, require_holdout=True)
    candidate = make_evaluation(validation_sharpe=1, validation_return=.01,
                                validation_drawdown=.02, validation_trades=30)
    assert gate.assess_validation(candidate).approved
    assert not gate.assess(candidate).approved
    recent = candidate.validation_metrics
    for change in ({"trades": 0}, {"total_return": 0}, {"total_return": -.01},
                   {"total_return": float("nan")}, {"sharpe_ratio": float("inf")}, {"max_drawdown": .11}):
        candidate.holdout_metrics = recent.model_copy(update=change)
        assert gate.apply(candidate, make_buy_signal()).action == SignalAction.HOLD
    candidate.holdout_metrics = recent
    assert gate.assess(candidate).approved
    candidate.validation_metrics = recent.model_copy(update={"trades": 19})
    assert not gate.assess(candidate).approved


@pytest.mark.parametrize("period, field", [("Development", "metrics"), ("Validation", "validation_metrics")])
def test_nonfinite_evidence_blocks_promotion_even_with_a_profitable_holdout(period, field):
    gate = StrategyPromotionGate(PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6), require_holdout=True)
    candidate = make_evaluation(validation_sharpe=1, validation_return=.01,
                                validation_drawdown=.02, validation_trades=30)
    candidate.holdout_metrics = candidate.validation_metrics
    assert gate.assess(candidate).approved
    metrics = getattr(candidate, field)
    for name in ("total_return", "sharpe_ratio", "max_drawdown", "win_rate", "profit_factor", "final_equity"):
        for invalid in (float("nan"), float("inf"), float("-inf")):
            bad = candidate.model_copy(update={field: metrics.model_copy(update={name: invalid})})
            decision = gate.assess_validation(bad)
            assert not decision.approved and decision.hard_failure
            assert period in decision.reason and name in decision.reason
            assert gate.apply(bad, make_buy_signal()).action == SignalAction.HOLD


def test_lossless_validation_allows_undefined_profit_factor():
    gate = StrategyPromotionGate(PromotionThresholds(0, 0, .1, 20, 1.1, .5, .4, .02, .6))
    candidate = make_evaluation(validation_sharpe=1, validation_return=.01,
                                validation_drawdown=.02, validation_trades=30, validation_win_rate=1)
    candidate.validation_metrics = BacktestMetrics.model_validate({
        **candidate.validation_metrics.model_dump(), "gross_profit": 500, "gross_loss": 0, "profit_factor": None,
    })
    assert gate.assess(candidate).approved


def test_promotion_gate_blocks_weak_buy_candidates() -> None:
    gate = StrategyPromotionGate(
        PromotionThresholds(
            min_validation_sharpe=0.25,
            min_validation_return=0.0,
            max_validation_drawdown=0.1,
            min_validation_trades=2,
            min_validation_profit_factor=1.3,
            min_validation_win_rate=0.55,
            min_validation_trade_coverage=0.4,
            max_validation_return_gap=0.02,
            max_validation_sharpe_gap=0.6,
        )
    )
    evaluation = make_evaluation(
        validation_sharpe=0.05,
        validation_return=-0.01,
        validation_drawdown=0.12,
        validation_trades=1,
        validation_win_rate=0.4,
    )

    gated_signal = gate.apply(evaluation, make_buy_signal())

    assert gated_signal.action == SignalAction.HOLD
    assert "Paper-trading gate blocked entry" in gated_signal.reason

    # The full backtest above clears these thresholds. A legacy report with no
    # separate validation must still block a new entry.
    legacy = evaluation.model_copy(update={"validation_metrics": None})
    signal = gate.apply(legacy, make_buy_signal())
    assert signal.action == SignalAction.HOLD and "validation is missing" in signal.reason

    empty = make_evaluation(validation_sharpe=0, validation_return=0, validation_drawdown=0,
                            validation_trades=0, validation_win_rate=0)
    assert gate.assess(empty).reason == "No trades closed during walk-forward validation."
    weak_sharpe = make_evaluation(validation_sharpe=-1.26, validation_return=.01, validation_drawdown=.02,
                                 validation_trades=27, validation_win_rate=.63)
    assert gate.assess(weak_sharpe).reason == "Validation Sharpe ratio -1.26 is below the required 0.25."


def test_promotion_gate_leaves_sell_signals_untouched() -> None:
    gate = StrategyPromotionGate(
        PromotionThresholds(
            min_validation_sharpe=0.25,
            min_validation_return=0.0,
            max_validation_drawdown=0.1,
            min_validation_trades=2,
            min_validation_profit_factor=1.3,
            min_validation_win_rate=0.55,
            min_validation_trade_coverage=0.4,
            max_validation_return_gap=0.02,
            max_validation_sharpe_gap=0.6,
        )
    )
    evaluation = make_evaluation(
        validation_sharpe=0.05,
        validation_return=-0.01,
        validation_drawdown=0.12,
        validation_trades=1,
    )
    sell_signal = TradeSignal(
        symbol="INFY.NS",
        action=SignalAction.SELL,
        confidence=0.51,
        reason="Exit candidate",
        strategy_id="strat-test",
    )

    gated_signal = gate.apply(evaluation, sell_signal)

    assert gated_signal.action == SignalAction.SELL
    assert gated_signal.reason == "Exit candidate"


def test_promotion_gate_blocks_borderline_buy_candidates() -> None:
    gate = StrategyPromotionGate(
        PromotionThresholds(
            min_validation_sharpe=0.25,
            min_validation_return=0.0,
            max_validation_drawdown=0.1,
            min_validation_trades=2,
            min_validation_profit_factor=1.0,
            min_validation_win_rate=0.45,
            min_validation_trade_coverage=0.4,
            max_validation_return_gap=0.02,
            max_validation_sharpe_gap=0.6,
        )
    )
    evaluation = make_evaluation(
        validation_sharpe=0.5,
        validation_return=0.01,
        validation_drawdown=0.02,
        validation_trades=2,
        validation_win_rate=0.5,
    )

    gated_signal = gate.apply(evaluation, make_buy_signal())

    assert gated_signal.action == SignalAction.HOLD
    assert gated_signal.confidence == 0.0
    assert "Paper-trading gate blocked entry" in gated_signal.reason
