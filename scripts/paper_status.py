"""Inspect local crypto paper evidence without starting workers or loading credentials."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def timestamp(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Expected a timezone-aware runtime timestamp")
    return parsed


def snapshot(root, *, now=None, stale_seconds=120):
    now = now or datetime.now(timezone.utc)
    if stale_seconds <= 0:
        raise ValueError("Heartbeat timeout must be positive")
    if not (root / "state").is_dir():
        raise ValueError("No local paper account found at this path")
    statuses = read_json(root / "state/runtime-status.json", {})
    report = read_json(root / "reports/latest-trading.json", {})
    orders = read_json(root / "trades/history.json", [])
    memory = read_json(root / "trade_memory/history.json", [])
    fills = {o["trade_id"] for o in orders if o["mode"] == "paper" and o["status"] == "FILLED"}
    closed = sum(t["status"] == "closed" and t["entry_trade_id"] in fills
                 and t.get("exit_trade_id") in fills for t in memory)
    lines = [f"Paper fills: {len(fills)} | Closed trades in memory: {closed}"]
    for name in ("research_worker", "trading_worker"):
        worker = statuses.get(name)
        if worker:
            heartbeat = timestamp(worker.get("heartbeat_at"))
            state = worker['state']
            if state != "stopped":
                if not heartbeat:
                    state = "UNKNOWN (no heartbeat)"
                elif (now - heartbeat).total_seconds() > stale_seconds:
                    state = f"STALE (last reported {state})"
                elif (heartbeat - now).total_seconds() > 5:
                    state = "UNKNOWN (heartbeat in the future)"
            lines.append(f"{name} {state} | heartbeat {worker.get('heartbeat_at') or 'unavailable'}")
            if worker.get("last_error"):
                lines.append(f"  Last error: {worker['last_error']}")
        else:
            lines.append(f"{name} UNKNOWN (no worker status)")
    started = timestamp(statuses.get("trading_worker", {}).get("started_at"))
    finished = timestamp(report.get("finished_at"))
    if started and finished and finished < started:
        lines.append("Previous session only. Waiting for the first paper check since restart.")
    lines.append(f"Latest paper check: {report.get('finished_at', 'none recorded')}")
    for row in report.get("results", []):
        order = row["latest_order"]
        lines.append(f"  {row['symbol']} {order['action']} / {order['status']} | {order['note']}")
        finalists = row.get("evolution", {}).get("promotion_finalists", [])
        recent = [trial["holdout_metrics"] for trial in finalists if trial.get("holdout_metrics")]
        if recent:
            losses = sum(m["total_return"] <= 0 for m in recent)
            lines.append(f"    Recent holdout | {losses}/{len(recent)} flat or negative after costs"
                         f" | {len(finalists)-len(recent)} missing")
            known = [m for m in recent if m.get("rule_exits") is not None]
            positive = [m["rule_exits"] for m in known if m["total_return"] > 0]
            both = sum(round(e["gross_profit"] - e["gross_loss"], 4) > 0 for e in positive)
            lines.append(f"    Exit audit | {both} profitable with and without cutoff sales"
                         f" | {len(positive)-both} relied on a cutoff sale | {len(recent)-len(known)} unknown")
            measured = [m["rule_exits"] for m in known if m["rule_exits"].get("before_costs") is not None
                        and m["rule_exits"].get("entry_notional")]
            if measured:
                # Show the first by pre-holdout rank. Never select a rule by holdout performance.
                sample = measured[0]
                net = round(sample["gross_profit"] - sample["gross_loss"], 4)
                gross = sample["before_costs"]
                negative = sum(e["before_costs"] <= 0 for e in measured)
                lines.append(f"    Strategy exits | {negative}/{len(measured)} flat or negative before costs")
                lines.append(f"    First by validation rank | {gross:+.2f} gross | {gross-net:.2f} costs"
                             f" | {net:+.2f} net | {10000*net/sample['entry_notional']:+.2f} bps on entry value")
    for symbol, reason in report.get("symbol_data_errors", {}).items():
        lines.append(f"  {symbol} data unavailable | {reason}")

    path = root / "target-checks.sqlite3"
    if not path.is_file():
        return lines + ["No forecast database yet."]
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""
            SELECT symbol, count(*), count(hit), count(CASE WHEN eligible=1 THEN hit END),
                   count(candidate), count(CASE WHEN probability<>base THEN 1 END),
                   datetime(max(start), 'unixepoch')
            FROM forecasts WHERE automatic=1 AND minutes=5 GROUP BY symbol ORDER BY symbol
        """).fetchall()
    lines.append("Automatic 5-minute forecasts | Counts include close and both price targets")
    for symbol, total, scored, eligible, trials, changed, latest in rows:
        lines.append(f"  {symbol} | {scored}/{total} scored | {eligible} eligible for learning | "
                     f"{trials} trial estimates | {changed} adjusted | latest {latest} UTC")
    if not rows:
        lines.append("  No automatic forecasts recorded yet.")
    return lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1] / "runtime/crypto_paper")
    parser.add_argument("--stale-seconds", type=int, default=120, help="Worker heartbeat timeout (default 120)")
    args = parser.parse_args()
    try:
        print("\n".join(snapshot(args.root, stale_seconds=args.stale_seconds)))
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
        parser.error(f"Unable to read paper evidence: {exc}")
