import json
from pathlib import Path
import runpy
import sqlite3
from datetime import datetime, timezone

import pytest

snapshot = runpy.run_path(str(Path(__file__).parents[1] / "scripts/paper_status.py"))["snapshot"]


def test_status_missing_account_or_history_is_read_only(tmp_path):
    with pytest.raises(ValueError, match="No local paper account"):
        snapshot(tmp_path)
    assert not list(tmp_path.iterdir())
    (tmp_path / "state").mkdir()
    lines = snapshot(tmp_path)
    assert "No forecast database yet." in lines
    assert "Latest paper check: none recorded" in lines
    assert list(tmp_path.iterdir()) == [tmp_path / "state"]


def test_status_distinguishes_stale_workers_prior_reports_and_holdout_losses(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "reports").mkdir()
    now = datetime(2026, 12, 19, 2, 30, tzinfo=timezone.utc)
    statuses = {
        "research_worker": {"state": "idle", "heartbeat_at": "2026-12-18T17:13:00Z"},
        "trading_worker": {"state": "running", "started_at": "2026-12-19T02:28:00Z",
                           "heartbeat_at": "2026-12-19T07:58:00+05:30"}}
    (tmp_path / "state/runtime-status.json").write_text(json.dumps(statuses))
    (tmp_path / "reports/latest-trading.json").write_text(json.dumps({
        "finished_at": "2026-12-18T17:12:00Z",
        "results": [{"symbol": "BTC", "latest_order": {"action": "HOLD", "status": "SKIPPED", "note": "wait"},
                     "evolution": {"promotion_finalists": [{"holdout_metrics": {"total_return": -.02}},
                                                          {"holdout_metrics": {"total_return": .01}}, {}]}}]}))
    output = "\n".join(snapshot(tmp_path, now=now))
    assert "research_worker STALE (last reported idle)" in output
    assert "trading_worker running" in output
    assert "Previous session only" in output
    assert "1/2 flat or negative after costs | 1 missing" in output
    assert "2 unknown" in output
    assert "trading_worker STALE" in "\n".join(snapshot(tmp_path, now=now, stale_seconds=60))


def test_cutoff_audit_keeps_both_return_checks(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "reports").mkdir()
    finalists = [{"holdout_metrics": {"total_return": total,
                  "rule_exits": {"gross_profit": profit, "gross_loss": 10}}}
                 for total, profit in ((-.01, 20), (.01, 5), (.01, 10), (.01, 20))]
    row = {"symbol": "SOL", "latest_order": {"action": "HOLD", "status": "SKIPPED", "note": "wait"},
           "evolution": {"promotion_finalists": finalists}}
    (tmp_path / "reports/latest-trading.json").write_text(json.dumps({"results": [row]}))
    output = "\n".join(snapshot(tmp_path))
    assert "1 profitable with and without cutoff sales | 2 relied on a cutoff sale | 0 unknown" in output


def test_margin_report_uses_entry_value_and_preserves_validation_order(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "reports").mkdir()
    finalists = [{"holdout_metrics": {"total_return": net / 10000,
                  "rule_exits": {"gross_profit": net+10, "gross_loss": 10, "entry_notional": 2000,
                                 "before_costs": net+4}}} for net in (-5, 10)]
    row = {"symbol": "SOL", "latest_order": {"action": "HOLD", "status": "SKIPPED", "note": "wait"},
           "evolution": {"promotion_finalists": finalists}}
    (tmp_path / "reports/latest-trading.json").write_text(json.dumps({"results": [row]}))
    output = "\n".join(snapshot(tmp_path))
    assert "1/2 flat or negative before costs" in output
    assert "-1.00 gross | 4.00 costs | -5.00 net | -25.00 bps" in output


def test_status_separates_fills_from_holds_and_scoring_from_adjustments(tmp_path):
    for directory in ("state", "trades", "trade_memory", "reports"):
        (tmp_path / directory).mkdir()
    fills = [{"trade_id": key, "mode": "paper", "status": "FILLED"} for key in ("a", "b")]
    (tmp_path / "trades/history.json").write_text(json.dumps(fills + [
        {"trade_id": "c", "mode": "paper", "status": "SKIPPED"}]))
    (tmp_path / "trade_memory/history.json").write_text(json.dumps([
        {"status": "closed", "entry_trade_id": "a", "exit_trade_id": "b"},
        {"status": "open", "entry_trade_id": "a"}]))
    (tmp_path / "reports/latest-trading.json").write_text(json.dumps({
        "results": [{"symbol": "ETH", "latest_order": {"action": "HOLD", "status": "SKIPPED", "note": "no signal"}}],
        "symbol_data_errors": {"SOL": "clock unavailable"}}))
    with sqlite3.connect(tmp_path / "target-checks.sqlite3") as db:
        db.executescript("""
            CREATE TABLE forecasts(symbol, minutes, automatic, hit, eligible, candidate, probability, base, start);
            INSERT INTO forecasts VALUES ('BTC',5,1,0,1,NULL,.5,.5,100),
                                         ('BTC',5,1,1,0,NULL,.5,.5,100),
                                         ('BTC',5,1,NULL,1,.52,.52,.5,400),
                                         ('BTC',5,0,1,1,.52,.52,.5,800);
        """)
    db.close()
    output = "\n".join(snapshot(tmp_path))
    assert "Paper fills: 2 | Closed trades in memory: 1" in output
    assert "ETH HOLD / SKIPPED | no signal" in output and "SOL data unavailable" in output
    assert "2/3 scored | 1 eligible for learning | 1 trial estimates | 1 adjusted" in output
