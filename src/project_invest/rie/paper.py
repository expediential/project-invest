"""Conservative read-only projection of a paper check and its fill history."""
from datetime import datetime
from statistics import fmean
from math import isfinite

from project_invest.domain.clock import utc_now
from project_invest.domain.models import ExecutionMode, OrderStatus, StrategyFamily, EntryFilter, SignalAction


def paper_facts(storage, symbol, research_id):
    check = storage.load_latest_report(stream="trading")
    facts = {"symbol": symbol, "check": None, "fills": None}
    if hasattr(storage, "load_trades"):
        # The local repository also returns [] when no ledger file exists.
        # An empty result by itself cannot establish a complete history.
        trades = storage.load_trades()
        if trades:
            matches = [o for o in trades if o.symbol == symbol and o.mode == ExecutionMode.PAPER
                       and o.status == OrderStatus.FILLED]
            now = utc_now()
            if any(o.timestamp.utcoffset() is None or o.timestamp > now for o in matches):
                facts["invalid_history"] = True
                matches = []
            else:
                facts["fills"] = len(matches)
            if matches:
                last = max(matches, key=lambda o: o.timestamp)
                facts["last_fill"] = {"date": last.timestamp.isoformat(), "side": last.action.value}
    if (not check or not check.report_id or symbol in check.symbol_data_errors
            or check.finished_at.utcoffset() is None or check.finished_at > utc_now()):
        return facts
    row = next((r for r in check.results if r.symbol == symbol), None)
    if not row:
        return facts
    order = row.latest_order
    if order.symbol != symbol or order.mode != ExecutionMode.PAPER:
        return facts
    facts.update(check=str(check.report_id), checked_at=check.finished_at.isoformat(),
                 matches_research=str(check.research_snapshot_id) == research_id,
                 action=order.action.value, status=order.status.value)
    # Project only recognized decisions, never forward the arbitrary order note.
    if order.status == OrderStatus.SKIPPED and order.action == SignalAction.HOLD:
        if order.note == "Multi-timeframe gate blocked buy: downtrend on 1h.":
            facts["blocked_by"] = "hourly_downtrend"
        elif order.note == (f"Entry deferred. Latest research could not verify {symbol} data: "
                            "research expired or has an invalid timestamp. Waiting for a fresh cycle."):
            facts["blocked_by"] = "research_time"
        elif order.note.startswith("No validated entry strategy (0 of "):
            facts["blocked_by"] = "validation"
        elif order.note.startswith("Waiting for an entry from "):
            facts["blocked_by"] = "signal"
    if check.research_snapshot_id is None:
        facts["matches_research"] = None
    if not facts["matches_research"] or check.interval != "15m" or order.candle_at is None:
        return facts
    # Only reconstruct a rule if the actual checked strategy can be identified.
    strategy = next((t.genome for t in row.evolution.selection_candidates()
                     if t.genome.strategy_id == order.strategy_id), None)
    if (not strategy or strategy.family != StrategyFamily.DONCHIAN
            or strategy.entry_filter != EntryFilter.ABOVE_VOLUME or not 1 <= strategy.long_window <= 500):
        return facts
    bars = storage.load_candles(symbol, check.interval, stage="processed")
    rows = [b for b in bars if b.timestamp <= order.candle_at][-(max(20, strategy.long_window)+1):]
    if (len(rows) <= max(20, strategy.long_window) or rows[-1].timestamp != order.candle_at
            or any(b.symbol != symbol or b.data_source != "binance_public_spot" or b.timestamp.tzinfo is None
                   or not all(map(isfinite, (b.close, b.high, b.volume))) or b.high < b.close
                   or b.close <= 0 or b.volume < 0 for b in rows)
            or any((b.timestamp-a.timestamp).total_seconds() != 900 for a, b in zip(rows, rows[1:]))):
        return facts
    last = rows[-1]
    facts["channel"] = dict(period=strategy.long_window, close=last.close, volume=last.volume,
                            high=max(x.high for x in rows[-strategy.long_window-1:-1]),
                            average=round(fmean(x.volume for x in rows[-21:-1]), 6))
    return facts


def describe_paper(facts):
    symbol = facts["symbol"]
    fills = facts["fills"]
    lines = [f"{symbol} · Recorded paper fills: {fills}." if fills is not None else
             f"{symbol} · No fill records available. The full trading history cannot be confirmed."]
    if facts.get("invalid_history"):
        lines = [f"{symbol} · Fill count unavailable. The ledger contains an invalid or future timestamp."]
    if last := facts.get("last_fill"):
        lines.append(f"Most recent paper fill was a {last['side']} at {last['date']}.")
    if facts["check"]:
        lines.append(f"Last paper check at {facts['checked_at']} [P1] · {facts['action']} / {facts['status']}.")
        if facts["matches_research"] is None:
            lines.append("No usable research snapshot was linked to this check.")
        elif not facts["matches_research"]:
            lines.append("That check used a different research snapshot.")
        reasons = {
            "hourly_downtrend": "The entry triggered. The completed one-hour trend was down, so the paper buy was blocked.",
            "research_time": "The report had expired or its timestamp was invalid. Entries wait for fresh research.",
            "validation": "No strategy met the requirements for a paper entry.",
            "signal": "A strategy qualified. Its entry conditions were still unmet.",
        }
        if reason := reasons.get(facts.get("blocked_by")):
            lines.append(reason)
        checked = datetime.fromisoformat(facts["checked_at"])
        if checked.utcoffset() is None or not 0 <= (utc_now()-checked).total_seconds() <= 180:
            lines.append("This is an older check. Current worker status is unconfirmed.")
        if channel := facts.get("channel"):
            lines.append(f"Close {channel['close']} vs prior {channel['period']}-bar high {channel['high']}. "
                         f"Volume {channel['volume']} vs prior 20-bar average {channel['average']}. "
                         "Both must be exceeded before further risk checks.")
    else:
        lines.append("No comparable paper check was found.")
    return "\n".join(lines)
