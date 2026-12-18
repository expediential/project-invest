"""Inspect local crypto paper evidence without starting workers or loading credentials."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def snapshot(root):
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
            lines.append(f"{name} last reported {worker['state']} at {worker['heartbeat_at']}")
            if worker.get("last_error"):
                lines.append(f"  Last error: {worker['last_error']}")
    lines.append(f"Latest paper check: {report.get('finished_at', 'none recorded')}")
    for row in report.get("results", []):
        order = row["latest_order"]
        lines.append(f"  {row['symbol']} {order['action']} / {order['status']} | {order['note']}")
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
    args = parser.parse_args()
    try:
        print("\n".join(snapshot(args.root)))
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
        parser.error(f"Unable to read paper evidence: {exc}")
