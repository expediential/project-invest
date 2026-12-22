import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj

import pytest

from project_invest.domain.models import (
    BacktestMetrics, EntryFilter, ExecutionMode, OrderStatus, RuleExitStats, SignalAction, StrategyFamily, StrategyGenome,
)
from project_invest.rie import engine
from project_invest.rie.engine import Engine, Query, assess
from project_invest.rie.evidence import explain, snapshot
from project_invest.rie.inference import Allocation, Completion, Profile, Unavailable
from project_invest.rie.paper import describe_paper, paper_facts
from project_invest.rie.planning import ResearchPlan, coverage, inspect_rows, validate_scope


def paper_storage():
    now = datetime.now(timezone.utc)
    genome = StrategyGenome(family=StrategyFamily.DONCHIAN, long_window=39,
                            entry_filter=EntryFilter.ABOVE_VOLUME)
    candles = [Obj(symbol="SOL/USDT", data_source="binance_public_spot",
                   timestamp=now-timedelta(minutes=15*i), high=20, close=18, volume=1)
               for i in range(40, 0, -1)]
    order = Obj(action=SignalAction.HOLD, mode=ExecutionMode.PAPER, symbol="SOL/USDT",
                status=OrderStatus.SKIPPED, candle_at=candles[-1].timestamp,
                strategy_id=genome.strategy_id, note="not for the model")
    row = Obj(symbol="SOL/USDT", latest_order=order, evolution=Obj(
              selection_candidates=lambda: [Obj(genome=genome)]))
    check = Obj(results=[row], report_id="p1", research_snapshot_id="s1", finished_at=now,
                interval="15m", symbol_data_errors={})
    return Obj(load_latest_report=lambda stream: check, load_trades=lambda: [],
               load_candles=lambda *args, **kwargs: candles)


def facts():
    rows = [dict(rank=i, family="donchian", window=39, return_pct=-.2, drawdown_pct=.3,
                 exits=12, net=-20., costs=6., without_best=-35., sharpe=-.1) for i in range(1, 15)]
    rows[12].update(return_pct=.15, net=15., costs=16., without_best=-21.)
    return dict(symbol="SOL/USDT", finalists=rows, source="s1", interval="15m",
                provider="binance_public_spot", finished="2026-12-20T06:30:00Z")


def test_no_history_is_not_evidence_of_zero_fills():
    storage = paper_storage()
    paper = paper_facts(storage, "SOL/USDT", "s1")
    assert paper["fills"] is None and paper["status"] == "SKIPPED"
    assert paper["channel"]["high"] == 20 and "note" not in paper
    assert "cannot be confirmed" in describe_paper(paper)
    assert "channel" not in paper_facts(storage, "SOL/USDT", "newer")
    storage.load_candles().pop(21)
    assert "channel" not in paper_facts(storage, "SOL/USDT", "s1")


def test_skip_does_not_hide_earlier_fill_and_other_symbols_are_excluded():
    s = paper_storage()
    filled = Obj(timestamp=datetime.now(timezone.utc), symbol="SOL/USDT", mode=ExecutionMode.PAPER,
                 status=OrderStatus.FILLED, action=SignalAction.BUY)
    s.load_trades = lambda: [filled, Obj(symbol="BTC/USDT"), s.load_latest_report("trading").results[0].latest_order]
    current = paper_facts(s, "SOL/USDT", "s1")
    assert current["fills"] == 1 and current["last_fill"]["side"] == "BUY"
    assert current["status"] == "SKIPPED"


def test_fill_and_check_dates_follow_the_verified_market_clock(monkeypatch):
    storage = paper_storage()
    check = storage.load_latest_report("trading")
    anchor = datetime(2024, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("project_invest.rie.paper.utc_now", lambda: anchor)
    fill = Obj(timestamp=anchor+timedelta(seconds=1), symbol="SOL/USDT", mode=ExecutionMode.PAPER,
               status=OrderStatus.FILLED, action=SignalAction.BUY)
    storage.load_trades = lambda: [fill]
    check.finished_at = fill.timestamp
    invalid = paper_facts(storage, "SOL/USDT", "s1")
    assert invalid["check"] is None and invalid["fills"] is None and "last_fill" not in invalid
    assert "future timestamp" in describe_paper(invalid)
    check.finished_at = fill.timestamp = anchor.replace(tzinfo=None)
    assert paper_facts(storage, "SOL/USDT", "s1")["invalid_history"]
    check.finished_at = fill.timestamp = anchor
    facts = paper_facts(storage, "SOL/USDT", "s1")
    assert facts["fills"] == 1 and "older check" not in describe_paper(facts)


def test_hourly_blocker_is_attributed_only_to_a_matching_paper_decision():
    storage = paper_storage()
    order = storage.load_latest_report("trading").results[0].latest_order
    order.note = "Multi-timeframe gate blocked buy: downtrend on 1h."
    paper = paper_facts(storage, "SOL/USDT", "s1")
    assert paper["blocked_by"] == "hourly_downtrend"
    assert "paper buy was blocked" in describe_paper(paper)
    order.note += " external text"
    assert "blocked_by" not in paper_facts(storage, "SOL/USDT", "s1")


def test_expired_research_is_distinct_from_a_failed_or_waiting_strategy():
    storage = paper_storage()
    check = storage.load_latest_report("trading")
    order = check.results[0].latest_order
    check.research_snapshot_id = None
    order.note = ("Entry deferred. Latest research could not verify SOL/USDT data: "
                  "research expired or has an invalid timestamp. Waiting for a fresh cycle.")
    current = paper_facts(storage, "SOL/USDT", "s1")
    assert current["matches_research"] is None and "channel" not in current
    assert "expired" in describe_paper(current) and "different research" not in describe_paper(current)
    check.research_snapshot_id = "s1"
    for note, reason in (("No validated entry strategy (0 of 30 approved).", "validation"),
                         ("Waiting for an entry from 1 validated strategy.", "signal")):
        order.note = note + " private detail"
        current = paper_facts(storage, "SOL/USDT", "s1")
        assert current["blocked_by"] == reason and "private detail" not in str(current)


def test_complete_holdout_even_when_winner_would_be_truncated():
    raw = facts()
    totals = coverage(raw["finalists"])
    assert totals["positive_returns"] == totals["positive_net"] == 1
    assert totals["positive_without_best"] == totals["positive_with_extra_costs"] == 0
    result = inspect_rows(raw, "stress", "best_return")
    assert "#13 " in result and "15.0000 USDT" in result and "double costs -1.0000" in result
    assert "+0.1500%" in inspect_rows(raw, "holdout", "all")
    assert "-0.2000%" in inspect_rows(raw, "holdout", "first_rank")


def holdout_snapshot(metrics):
    trial = Obj(holdout_metrics=metrics, genome=StrategyGenome(family=StrategyFamily.DONCHIAN))
    row = Obj(symbol="SOL/USDT", evolution=Obj(promotion_finalists=[trial]))
    report = Obj(report_id="r1", provider="binance_public_spot", interval="15m",
                 symbol_data_errors={}, catalog_observations={}, finished_at=datetime.now(timezone.utc),
                 results=[row])
    return snapshot(Obj(load_latest_report=lambda stream: report), row.symbol)


def test_snapshot_rejects_impossible_profit_after_removing_only_winner():
    exits = RuleExitStats(trades=1, wins=1, gross_profit=50, gross_loss=0,
                          largest_win=10, initial_capital=10000)
    metrics = BacktestMetrics(trades=1, win_rate=1, total_return=.005, sharpe_ratio=.4,
                              max_drawdown=.02, profit_factor=None, final_equity=10050, rule_exits=exits,
                              gross_profit=50, gross_loss=0, largest_win=50)
    with pytest.raises(Unavailable, match="Inconsistent rule-exit"):
        holdout_snapshot(metrics)
    metrics.rule_exits.largest_win = 50
    assert holdout_snapshot(metrics)["finalists"][0]["without_best"] == 0


def test_cutoff_only_result_preserves_holdout_without_inventing_exit_stress():
    exits = RuleExitStats(trades=0, wins=0, gross_profit=0, gross_loss=0, largest_win=0,
                          initial_capital=10000, entry_notional=0, before_costs=0)
    raw = holdout_snapshot(Obj(total_return=.01, sharpe_ratio=.4, max_drawdown=.02, rule_exits=exits))
    totals = coverage(raw["finalists"])
    assert totals["positive_returns"] == 1 and totals["measured_costs"] == totals["rule_exit_results"] == 0
    assert "+1.0000%" in inspect_rows(raw, "holdout", "all")
    assert "no completed rule exits" in explain(raw).lower()
    result = inspect_rows(raw, "stress", "best_return")
    assert "no completed rule exits" in result.lower()
    assert "profitable" not in result and "double costs" not in result


def test_stress_counts_only_observed_exits_and_keeps_zero_separate_from_missing():
    raw = facts()
    rows = raw["finalists"][:4]
    raw["finalists"] = rows
    rows[0].update(return_pct=1., exits=0, net=0., costs=0., without_best=0.)
    rows[1].update(net=10., costs=4., without_best=2.)
    rows[2]["costs"] = None
    for key in ("exits", "net", "costs", "without_best"):
        del rows[3][key]
    totals = coverage(rows)
    assert totals["finalists"] == 4 and totals["rule_exit_results"] == 2
    assert totals["positive_net"] == totals["positive_without_best"] == 1
    assert totals["measured_costs"] == totals["positive_with_extra_costs"] == 1
    result = inspect_rows(raw, "stress", "all")
    assert "1/2 profitable" in result and "1/1 profitable" in result
    assert "#1 donchian (39) · no completed rule exits" in result
    assert "#4 donchian (39) · missing exit breakdown" in result


def test_stress_separates_cost_losses_from_weak_entries_and_missing_data():
    raw = facts()
    raw["finalists"] = raw["finalists"][:6]
    for row, (gross, net) in zip(raw["finalists"], [(3.67, -38.7), (-5, -8), (5, 0),
                                                  (None, -1), (.00001, -1), (12, 10)], strict=True):
        row.update(before_costs=gross, net=net, costs=None if gross is None else gross-net)
    totals = coverage(raw["finalists"])
    assert totals["cost_samples"] == 5 and totals["positive_before_costs"] == 3
    assert totals["erased_by_costs"] == 2
    result = inspect_rows(raw, "stress", "all")
    assert "Before costs, 3/5 were profitable. Costs erased the profit for 2." in result
    strongest = inspect_rows(raw, "stress", "best_return")
    assert "#1 " in strongest and "#2 " not in strongest and "net +0.0000" not in strongest


def setup_engine(tmp_path, monkeypatch, replies):
    p = Profile(name="test", roles=["general"], model="qwen", backend="ollama",
                port=11434, device="cpu", ram_mib=1024)
    service = Engine(paper_storage(), tmp_path, Allocation(profiles=[p], quota_mib=32))
    monkeypatch.setattr(engine, "discover", lambda: {})
    monkeypatch.setattr(engine, "snapshot", lambda *args: facts())
    monkeypatch.setattr(Allocation, "choose", lambda *args: p)
    async def chat(profile, system, prompt, tokens, *, schema):
        assert "not for the model" not in prompt
        assert "paper" in schema["properties"]["tool"]["enum"]
        return Completion(replies.pop(0), .3, .1, 10)
    monkeypatch.setattr(service.client, "chat", chat)
    return service


def test_model_directs_but_cannot_write_fills_or_invent_numbers(tmp_path, monkeypatch):
    reply = '{"tool":"paper","focus":"all","cross_check":"stress"}'
    e = setup_engine(tmp_path, monkeypatch, [reply]*2)
    data = asyncio.run(e.ask(Query(symbol="SOL/USDT", question="Did SOL trade?", profile="auto")))
    assert data["tools"] == ["paper","stress"]
    assert data["sources"] == {"P1":"p1","S1":"s1"}
    assert data["grounded"] and len(data["passes"]) == 2
    assert "SKIPPED" in data["answer"] and "+15.0000 USDT" in data["answer"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("reply", [
    '{"tool":"buy","focus":"all","cross_check":"none"}',
    '{"tool":"paper","focus":"all","cross_check":"none","fills":4}',
    '{"tool":"paper","tool":"stress","focus":"best_return","cross_check":"paper"}',
])
def test_plan_fails_closed(tmp_path, monkeypatch, reply):
    e = setup_engine(tmp_path, monkeypatch, [reply])
    with pytest.raises(Unavailable, match="Invalid research plan"):
        asyncio.run(e.ask(Query(symbol="SOL/USDT", profile="auto", save=True)))
    assert not list(tmp_path.iterdir())


def test_unknown_does_not_execute_cross_check(tmp_path, monkeypatch):
    e = setup_engine(tmp_path, monkeypatch, ['{"tool":"unknown","focus":"all","cross_check":"paper"}'])
    result = asyncio.run(e.ask(Query(symbol="SOL/USDT", profile="auto", budget="fast")))
    assert result["answer"].startswith("Unknown") and not result["tools"]
    assert "paper" not in result


def test_prose_guard_rejects_unrelated_symbols_and_sources():
    assert assess("BTC lost -0.2% [S1]", facts())
    assert assess("SOL had a fill. [S1]", facts())
    assert assess("SOL [S1] [S7]", facts())


def test_missing_comparison_and_unsuitable_ledger_routes():
    paper = ResearchPlan(tool="paper", focus="best_return", cross_check="none")
    plan = validate_scope(paper, "Compare fees and recorded fills", "SOL/USDT")
    assert plan.tool == "paper" and plan.cross_check == "stress" and plan.focus == "all"
    for question in ("What will ETH be worth next December?", "What does RSI show?",
                     "Did BTC trade?", "Show the forecast"):
        assert validate_scope(paper, question, "ETH/USDT").tool == "unknown"


def test_multistage_checks_only_use_authorized_sources(tmp_path, monkeypatch):
    reply = '{"tool":"stress","focus":"best_return","cross_check":"none"}'
    service = setup_engine(tmp_path, monkeypatch, [reply] * 4)
    data = asyncio.run(service.ask(Query(symbol="SOL/USDT", question="What if fees double?",
                                         budget="research", profile="auto")))
    assert [p["stage"] for p in data["passes"]] == ["plan", "alternative", "review", "final"]
    assert data["tools"] == ["stress"] and "paper" not in data
    assert "#13 " in data["answer"] and "#1 " in data["answer"]
