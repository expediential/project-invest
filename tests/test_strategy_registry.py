from __future__ import annotations

from datetime import datetime, timezone

from project_invest.domain.models import (
    BacktestMetrics,
    EvolutionReport,
    ExecutionMode,
    ExecutionOrder,
    OrderStatus,
    SignalAction,
    StrategyEvaluation,
    StrategyGenome,
    StrategyRegistryEntry,
    StrategyRegistryStatus,
    TradeSignal,
)
from project_invest.services.strategy_registry import StrategyRegistryService


def make_metrics(sharpe: float = 1.5, total_return: float = 0.01) -> BacktestMetrics:
    return BacktestMetrics(
        total_return=total_return,
        sharpe_ratio=sharpe,
        max_drawdown=0.03,
        win_rate=0.6,
        profit_factor=1.4,
        trades=3,
        final_equity=101000.0,
    )


def make_evaluation(strategy_id: str, score: float = 2.0) -> StrategyEvaluation:
    genome = StrategyGenome(strategy_id=strategy_id)
    metrics = make_metrics()
    return StrategyEvaluation(
        genome=genome,
        metrics=metrics,
        validation_metrics=metrics,
        robustness_score=0.4,
        score=score,
    )


def test_seed_genomes_prefers_active_and_non_retired_entries() -> None:
    service = StrategyRegistryService()
    active_genome = StrategyGenome(strategy_id="active-seed")
    candidate_genome = StrategyGenome(strategy_id="candidate-seed")
    retired_genome = StrategyGenome(strategy_id="retired-seed")

    entries = [
        StrategyRegistryEntry(
            symbol="RELIANCE.NS",
            genome=retired_genome,
            status=StrategyRegistryStatus.RETIRED,
            last_score=9.0,
        ),
        StrategyRegistryEntry(
            symbol="RELIANCE.NS",
            genome=candidate_genome,
            status=StrategyRegistryStatus.CANDIDATE,
            last_score=2.5,
        ),
        StrategyRegistryEntry(
            symbol="RELIANCE.NS",
            genome=active_genome,
            status=StrategyRegistryStatus.ACTIVE,
            last_score=1.0,
        ),
    ]

    seeds = service.seed_genomes(entries, limit=3)

    assert [seed.strategy_id for seed in seeds] == ["active-seed", "candidate-seed"]
    assert service.seed_genomes(entries, limit=1, exclude_ids={"active-seed"}) == [candidate_genome]


def test_family_diversity_precedes_both_registry_caps():
    service = StrategyRegistryService(max_entries_per_symbol=6, diversify_families=True)
    entries = [
        StrategyRegistryEntry(symbol="SOL/USDT", genome=StrategyGenome(strategy_id=str(i), family=family),
                              last_score=10-i)
        for i, family in enumerate(["aroon"] * 7 + ["donchian", "bollinger", "roc"])
    ]
    entries[-1].status = StrategyRegistryStatus.RETIRED
    entries[6].status = StrategyRegistryStatus.ACTIVE
    kept = service.update_registry("SOL/USDT", entries, None, entries[6].genome,
        ExecutionOrder(mode="paper", symbol="SOL/USDT", action="HOLD", status="SKIPPED", quantity=0,
                       requested_price=100, fee_paid=0, note="Holding", strategy_id="6"),
        True, datetime.now(timezone.utc), research_cycle=False)
    assert [e.genome.strategy_id for e in kept] == ["6", "7", "8", "0", "1", "2"]
    assert [g.strategy_id for g in service.seed_genomes(kept, limit=3, exclude_ids={"6"})] == ["0", "7", "8"]


def test_update_registry_tracks_realized_sell_outcome_and_demotes_closed_strategy() -> None:
    service = StrategyRegistryService()
    finished_at = datetime(2026, 3, 14, tzinfo=timezone.utc)
    executed_genome = StrategyGenome(strategy_id="strat-executed")
    champion = make_evaluation("strat-fresh", score=2.8)
    evolution = EvolutionReport(
        symbol="RELIANCE.NS",
        population_size=8,
        generations=4,
        champion=champion,
        leaderboard=[champion],
        latest_signal=TradeSignal(
            symbol="RELIANCE.NS",
            action=SignalAction.SELL,
            confidence=0.72,
            reason="Exit",
            strategy_id=executed_genome.strategy_id,
        ),
    )
    previous = [
        StrategyRegistryEntry(
            symbol="RELIANCE.NS",
            genome=executed_genome,
            status=StrategyRegistryStatus.ACTIVE,
            last_score=1.4,
            paper_entry_count=1,
        )
    ]
    sell_order = ExecutionOrder(
        mode=ExecutionMode.PAPER,
        symbol="RELIANCE.NS",
        action=SignalAction.SELL,
        status=OrderStatus.FILLED,
        quantity=2,
        requested_price=100.0,
        fill_price=102.0,
        fee_paid=0.2,
        realized_pnl=3.8,
        note="Position closed.",
        strategy_id=executed_genome.strategy_id,
    )

    updated = service.update_registry(
        symbol="RELIANCE.NS",
        previous_entries=previous,
        evolution=evolution,
        executed_genome=executed_genome,
        latest_order=sell_order,
        position_active=False,
        finished_at=finished_at,
    )

    executed_entry = next(entry for entry in updated if entry.genome.strategy_id == "strat-executed")
    champion_entry = next(entry for entry in updated if entry.genome.strategy_id == "strat-fresh")

    assert executed_entry.paper_exit_count == 1
    assert executed_entry.win_count == 1
    assert executed_entry.cumulative_realized_pnl == 3.8
    assert executed_entry.status == StrategyRegistryStatus.CANDIDATE
    assert champion_entry.last_score == 2.8

    # Break-even after costs counts as a closed trade, never as a profitable exit.
    for pnl, wins, losses in ((0., 0, 0), (-.01, 0, 1)):
        result = service.update_registry(
            "RELIANCE.NS", previous, evolution, executed_genome,
            sell_order.model_copy(update={"realized_pnl": pnl}), False, finished_at, research_cycle=False)
        entry = next(e for e in result if e.genome.strategy_id == executed_genome.strategy_id)
        assert (entry.paper_exit_count, entry.win_count, entry.loss_count) == (1, wins, losses)

    # A fill can refer to an older snapshot than the current research registry.
    latest = StrategyRegistryEntry(symbol="RELIANCE.NS", genome=champion.genome,
                                   last_score=4.1, stale_cycles=2)
    untouched = StrategyRegistryEntry(symbol="RELIANCE.NS", genome=StrategyGenome(),
                                      last_score=1, stale_cycles=9)
    filled = service.update_registry(
        "RELIANCE.NS", [*previous, latest, untouched], evolution, executed_genome,
        sell_order, False, finished_at, research_cycle=False,
    )
    by_id = {entry.genome.strategy_id: entry for entry in filled}
    assert by_id["strat-executed"].paper_exit_count == 1
    assert by_id["strat-fresh"] == latest
    assert by_id[untouched.genome.strategy_id] == untouched
