import asyncio
from datetime import timedelta
from types import SimpleNamespace as Obj
from uuid import uuid4

import pytest

from project_invest.domain.clock import utc_now
from project_invest.domain.models import BacktestMetrics, RuleExitStats
from project_invest.rie import automatic, engine, planning
from project_invest.rie.automatic import AutomaticResearch
from project_invest.rie.engine import Engine
from project_invest.rie.inference import Allocation, Completion, Unavailable
from project_invest.rie.memory import Notebook
from project_invest.rie.review_history import previous_review


def prepare(tmp_path, monkeypatch):
    now = utc_now()
    symbol = "SOL/USDT"
    statuses = [Obj(component=name, state=state, started_at=now-timedelta(minutes=10),
                    heartbeat_at=now, last_success_at=now, next_cycle_at=None, last_error=None)
                for name, state in (("launcher", "running"), ("trading_worker", "idle"),
                                    ("research_worker", "idle"))]
    order = Obj(symbol=symbol, mode="paper", candle_interval="15m", candle_source="binance_public_spot",
                candle_at=now-timedelta(minutes=20))
    row = Obj(symbol=symbol, latest_order=order, evolution=Obj(promotion_finalists=[]))
    common = dict(interval="15m", symbol_data_errors={}, results=[row], catalog_observations={})
    reports = dict(research=Obj(**common, report_id="a", provider="binance_public_spot",
                                finished_at=now-timedelta(minutes=1)),
                   trading=Obj(**common, report_id="p", research_snapshot_id="a",
                               provider="cache", finished_at=now))
    storage = Obj(load_runtime_statuses=lambda: statuses, list_jobs=lambda: [],
                  load_latest_report=lambda stream: reports[stream], load_trade_memory=lambda: [])
    service = Engine(storage, tmp_path, Allocation(approved=True, quota_mib=16))
    cfg = Obj(research_symbols=[symbol], worker_stale_seconds=120, research_loop_seconds=21600,
              research_cycle_timeout_seconds=7200)
    monkeypatch.setattr(engine, "discover", lambda: {})
    monkeypatch.setattr(Allocation, "choose", lambda *args: Obj(name="test", model="qwen"))
    prompts = []

    async def chat(profile, system, prompt, *args, **kwargs):
        prompts.append(prompt)
        return Completion('{"tool":"stress","focus":"best_return","cross_check":"none"}', 1, .2, 20)

    monkeypatch.setattr(service.client, "chat", chat)
    return AutomaticResearch(service, cfg), cfg, prompts


def test_background_review_learns_from_changed_verified_set_and_survives_restart(tmp_path, monkeypatch):
    job, cfg, prompts = prepare(tmp_path, monkeypatch)
    book = job.engine.book
    asyncio.run(job.tick())
    assert len(prompts) == 1 and '"closed":0' in prompts[0]
    first, = book.export()
    assert first["kind"] == "automatic" and first["source"] == "a" and first["model"] == "qwen"
    assert "No verified closed" in first["body"]
    book.remove(first["id"])
    job = AutomaticResearch(job.engine, cfg)
    asyncio.run(job.tick())
    assert len(prompts) == 1 and not book.export()
    rows = [dict(net=-1.5, family="donchian", exit_id="do-not-send")]
    for module in (automatic, planning):
        monkeypatch.setattr(module, "verified_outcomes", lambda *args: rows)
    asyncio.run(job.tick())
    assert len(prompts) == 2 and "do-not-send" not in prompts[1]
    assert '"losses":1' in prompts[1] and "stress all" in prompts[1]
    assert "net -1.5000 USDT" in book.export()[0]["body"]
    job.engine.storage.load_latest_report("research").report_id = "b"
    job.engine.storage.load_latest_report("trading").research_snapshot_id = "b"
    asyncio.run(job.tick())
    assert len(prompts) == 3 and book.export()[0]["source"] == "b"
    assert job.status["markets"]["SOL/USDT"]["closed"] == 1


@pytest.mark.parametrize("reason", ["busy", "old", "starting", "stale", "job", "future", "other",
                                    "mock", "pending", "offline", "crash", "changed", "stale_bar"])
def test_defer_without_saving_then_retry(tmp_path, monkeypatch, reason):
    job, cfg, prompts = prepare(tmp_path, monkeypatch)
    lake = job.engine.storage
    worker = lake.load_runtime_statuses()[-1]
    check = lake.load_latest_report("trading")
    order = check.results[0].latest_order
    with monkeypatch.context() as patch:
        if reason == "busy":
            patch.setattr(worker, "state", "running")
        elif reason == "old":
            patch.setattr(worker, "started_at", worker.started_at-timedelta(hours=1))
        elif reason == "starting":
            patch.setattr(worker, "next_cycle_at", utc_now()+timedelta(seconds=10))
        elif reason == "stale":
            patch.setattr(worker, "heartbeat_at", utc_now()-timedelta(minutes=10))
        elif reason == "job":
            patch.setattr(lake, "list_jobs", lambda: [Obj(status="running")])
        elif reason == "future":
            patch.setattr(check, "finished_at", utc_now()+timedelta(hours=1))
        elif reason == "other":
            patch.setattr(check, "research_snapshot_id", "b")
        elif reason == "mock":
            patch.setattr(order, "candle_source", "mock")
        elif reason == "stale_bar":
            patch.setattr(order, "candle_at", utc_now()-timedelta(hours=1))
        elif reason == "pending":
            patch.setattr(job.engine, "pending", 1)
        else:
            async def fail(*args, **kwargs):
                if reason == "offline":
                    raise Unavailable("Offline")
                if reason == "changed":
                    patch.setattr(check, "research_snapshot_id", "changed")
                    return Completion('{"tool":"stress","focus":"all","cross_check":"none"}', 1, .2, 20)
                raise RuntimeError("sensitive")

            patch.setattr(job.engine.client, "chat", fail)
        asyncio.run(job.tick())
        assert not prompts and not job.engine.book.export() and "sensitive" not in str(job.status)
    asyncio.run(job.tick())
    assert len(job.engine.book.export()) == 1


def archived_case(job):
    storage = job.engine.storage
    current = storage.load_latest_report("research")
    metrics = BacktestMetrics(trades=4, win_rate=.5, total_return=.001, sharpe_ratio=1.,
        max_drawdown=.01, profit_factor=1.25, final_equity=10010, rule_exits=RuleExitStats(
            trades=4, wins=2, gross_profit=50, gross_loss=40, largest_win=31, initial_capital=10000))
    trial = Obj(holdout_metrics=metrics)
    row = Obj(symbol="SOL/USDT", evolution=Obj(promotion_finalists=[trial]))
    report = Obj(report_id=uuid4(), provider=current.provider, interval=current.interval,
                 finished_at=current.finished_at-timedelta(hours=6), results=[row], symbol_data_errors={})
    storage.load_archived_report = lambda key, stream: report
    job.engine.book.record_review(row.symbol, "prior", str(report.report_id), "private claim 999", "qwen")
    return report


def test_prior_review_changes_question_from_verified_archive_only(tmp_path, monkeypatch):
    job, cfg, prompts = prepare(tmp_path, monkeypatch)
    prior = archived_case(job)
    job = AutomaticResearch(job.engine, cfg)
    asyncio.run(job.tick())
    prompt, = prompts
    assert '"profitable_without_best":0' in prompt and '"profitable":1' in prompt
    assert "stress all strategies" in prompt and "private claim" not in prompt
    assert '"closed":0' in prompt and '"current_simulation"' in prompt
    note = job.engine.book.export()[0]
    assert str(prior.report_id) in note["body"] and "may overlap" in note["body"]
    assert "no measured exits" in note["body"]


def test_previous_cost_loss_changes_automatic_review_focus(tmp_path, monkeypatch):
    job, _, prompts = prepare(tmp_path, monkeypatch)
    prior = archived_case(job)
    metrics = prior.results[0].evolution.promotion_finalists[0].holdout_metrics
    metrics.rule_exits.before_costs = 3.67
    metrics.rule_exits.gross_loss = 88.7
    metrics.total_return = -.00387
    metrics.final_equity = 9961.3
    metrics.profit_factor = 50 / 88.7
    asyncio.run(job.tick())
    prompt, = prompts
    assert '"erased_by_costs":1' in prompt and "gains lost to costs" in prompt


@pytest.mark.parametrize("case", ["future", "foreign", "mismatch", "deleted", "error", "missing", "manual"])
def test_review_history_ignores_unusable_or_removed_sources(tmp_path, monkeypatch, case):
    job, _, _ = prepare(tmp_path, monkeypatch)
    prior = archived_case(job)
    if case == "future":
        prior.finished_at = utc_now()
    elif case == "foreign":
        prior.results[0].symbol = "ETH/USDT"
    elif case == "mismatch":
        prior.report_id = uuid4()
    elif case == "error":
        prior.symbol_data_errors = {"SOL/USDT": "stale"}
    elif case == "missing":
        job.engine.storage.load_archived_report = lambda key, stream: None
    else:
        job.engine.book.remove(job.engine.book.export()[0]["id"])
        if case == "manual":
            job.engine.book.save("SOL/USDT", "finding", str(prior.report_id), "private claim")
    assert previous_review(job.engine, "SOL/USDT", "a") is None


def test_bounded_history_never_evicts_manual_notes_or_saves_duplicates(tmp_path):
    book = Notebook(tmp_path, Allocation(quota_mib=16))
    book.save("SOL/USDT", "finding", "test", "manual")
    for i in range(16):
        assert book.record_review("SOL/USDT", str(i), "report", "review", "qwen")
        assert not book.record_review("SOL/USDT", str(i), "report", "review", "qwen")
    assert len(book.export()) == 13 and book.export()[-1]["body"] == "manual"
    with pytest.raises(Unavailable):
        book.record_review("SOL/USDT", "oversize", "report", "a"*6001, "qwen")
    assert len(book.export()) == 13 and not book.reviewed_at("SOL/USDT", "oversize")
