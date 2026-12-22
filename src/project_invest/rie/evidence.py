"""Read-only projections. No file paths, report notes, settings or broker passed to a model."""
from datetime import timedelta
import math
import re

from project_invest.services.feature_engineering import FeatureEngineeringEngine
from project_invest.services.strategy_promotion import without_largest_win
from .inference import Unavailable


def market(rows, symbol, source, interval):
    if len(rows) < 21:
        raise Unavailable("Insufficient historical bars.")
    for i, bar in enumerate(rows):
        if (bar.data_source != source or bar.symbol != symbol or bar.timestamp.tzinfo is None
                or not all(map(math.isfinite, (bar.open, bar.high, bar.low, bar.close, bar.volume)))
                or not 0 < bar.low <= min(bar.close, bar.open) <= max(bar.open, bar.close) <= bar.high
                or bar.volume < 0):
            raise Unavailable("Unverifiable market data.")
        if i:
            delta = bar.timestamp - rows[i-1].timestamp
            if delta <= timedelta() or (source == "binance_public_spot" and interval == "15m"
                                        and delta != timedelta(minutes=15)):
                raise Unavailable("Missing or unordered candles.")
    last = FeatureEngineeringEngine().build_feature_rows(rows)[-1]
    return {"last_bar": last.timestamp.isoformat(), "close": last.close, "sma_20": last.sma_20,
            "rsi_14": last.rsi_14, "volume_zscore_20": last.volume_zscore_20,
            "closes": [bar.close for bar in rows[-48:]]}


def snapshot(storage, symbol):
    r = storage.load_latest_report(stream="research")
    if (not r or not r.report_id or r.provider not in ("binance_public_spot", "yahoo")
            or not re.fullmatch(r"\d{1,3}[mhd]", r.interval) or symbol in r.symbol_data_errors):
        raise Unavailable("No supported research snapshot for this symbol.")
    row = next((x for x in r.results if x.symbol == symbol), None)
    if row is None:
        raise Unavailable("Symbol missing from the last research run.")
    stamp = max((o.last_input_candle for o in r.catalog_observations.get(symbol, {}).values()), default=None)
    result = dict(source=str(r.report_id), provider=r.provider, symbol=symbol,
                  finished=r.finished_at.isoformat(), interval=r.interval, finalists=[])
    if stamp and stamp.tzinfo and stamp <= r.finished_at:
        data = storage.load_candles(symbol, r.interval, stage="processed")
        bars = [b for b in data if b.timestamp.tzinfo and b.timestamp <= stamp][-96:]
        if bars and bars[-1].timestamp == stamp:
            result["market"] = market(bars, symbol, r.provider, r.interval)
    for rank, trial in enumerate(row.evolution.promotion_finalists, 1):
        m = trial.holdout_metrics
        if m is None:
            continue
        x = m.rule_exits
        g = trial.genome
        if not all(map(math.isfinite, (m.total_return, m.sharpe_ratio, m.max_drawdown))):
            raise Unavailable("Invalid holdout evidence.")
        entry = dict(rank=rank, family=g.family.value, window=g.long_window,
                     return_pct=round(m.total_return*100, 4), sharpe=round(m.sharpe_ratio, 3),
                     drawdown_pct=round(m.max_drawdown*100, 4))
        if x:
            if not all(math.isfinite(v) for v in (x.pnl, x.largest_win, x.cost_drag) if v is not None):
                raise Unavailable("Invalid exit evidence.")
            entry["exits"] = x.trades
            if x.trades:
                remaining = without_largest_win(m)
                if remaining is None:
                    raise Unavailable("Inconsistent rule-exit evidence.")
                entry.update(net=x.pnl, costs=x.cost_drag, before_costs=x.before_costs, without_best=remaining)
        result["finalists"].append(entry)
    return result


def explain(facts):
    lines = [f"{facts['symbol']} · {facts['provider']} · {facts['interval']} · {facts['finished']}"]
    if data := facts.get("market"):
        lines.append(f"Last research close {data['close']} · 20-bar average {data['sma_20']} · RSI {data['rsi_14']}")
    else:
        lines.append("No matching dated price series available.")
    rows = facts["finalists"]
    if not rows:
        lines.append("No recorded final holdout results.")
    for item in rows:
        line = f"#{item['rank']} {item['family']} ({item['window']}) returned {item['return_pct']}% after costs"
        if item.get("exits") == 0:
            line += ". No completed rule exits"
        elif "net" in item:
            line += f". {item['exits']} rule exits netted {item['net']}, or {item['without_best']} without the largest win"
        lines.append(line + ".")
    lines.append("Historical simulation only. Check the paper ledger for fills.")
    return "\n".join(lines)
