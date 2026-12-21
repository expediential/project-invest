"""Read-only, reconciled paper round trips for research context."""
from collections import Counter
from datetime import datetime, timezone
from math import fsum, isfinite
import re

from project_invest.domain.models import (
    ExecutionMode, ExecutionOrder, OrderStatus, SignalAction, StrategyFamily,
    TradeMemoryOutcome, TradeMemoryRecord, TradeMemoryStatus,
)


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value)


def _valid_fill(order, action):
    return (
        order.mode == ExecutionMode.PAPER and order.status == OrderStatus.FILLED
        and order.action == action and isinstance(order.timestamp, datetime)
        and order.timestamp.utcoffset() is not None
        and all(type(v) in (float, int) and isfinite(v) and v > 0
                for v in (order.quantity, order.fill_price, order.requested_price))
        and type(order.fee_paid) in (float, int) and isfinite(order.fee_paid) and order.fee_paid >= 0
    )


def _outcome(record, buy, sell, now):
    if not (_valid_fill(buy, SignalAction.BUY) and _valid_fill(sell, SignalAction.SELL)
            and buy.timestamp < sell.timestamp <= now
            and buy.timestamp == record.opened_at and sell.timestamp == record.closed_at
            and buy.quantity == sell.quantity == record.quantity
            and buy.fill_price == record.entry_price and sell.fill_price == record.exit_price
            and buy.fee_paid == record.entry_fee and sell.fee_paid == record.exit_fee
            and buy.realized_pnl == 0
            and isinstance(record.strategy_family, StrategyFamily)
            and buy.strategy_family == sell.strategy_family == record.strategy_family
            and buy.strategy_id and buy.strategy_id == sell.strategy_id == record.strategy_id):
        return None

    # Mirror Position.cost_basis and PaperBroker._execute_sell. Slippage is
    # already in the full-precision fill prices. Round each cash movement once.
    cost = round(buy.quantity * buy.fill_price + buy.fee_paid, 4)
    proceeds = round(sell.quantity * sell.fill_price - sell.fee_paid, 4)
    if not (isfinite(cost) and cost > 0 and isfinite(proceeds) and proceeds >= 0):
        return None
    net = round(proceeds - cost, 4)
    pct = round(net / cost * 100, 4)
    outcome = TradeMemoryOutcome.WIN if net > 0 else (
        TradeMemoryOutcome.LOSS if net < 0 else TradeMemoryOutcome.FLAT)
    if not (isfinite(pct) and net == sell.realized_pnl == record.realized_pnl
            and pct == record.return_pct and record.outcome == outcome
            and record.success_label == int(net > 0)):
        return None
    return dict(exit_id=sell.trade_id, closed_at=sell.timestamp.astimezone(timezone.utc).isoformat(),
                net=net, return_pct=pct, family=record.strategy_family.value, symbol=record.symbol)


def verified_outcomes(storage, symbol: str, now: datetime) -> list[dict]:
    """Return closed paper outcomes in UTC order. Return units are percentage points.

    Reject ambiguous IDs on either side of the join. The broker permits one
    position per symbol, so the next fill on that symbol must be the exit.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("A timezone-aware reconciliation time is required.")
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9.&/-]{0,24}", symbol):
        return []
    records = [r for r in storage.load_trade_memory() if isinstance(r, TradeMemoryRecord)]
    references = Counter(i for r in records for i in (r.entry_trade_id, r.exit_trade_id) if _identifier(i))
    memory_ids = Counter(r.memory_id for r in records if _identifier(r.memory_id))
    candidates = {r.entry_trade_id: r for r in records
                  if r.symbol == symbol and r.status == TradeMemoryStatus.CLOSED
                  and _identifier(r.memory_id) and memory_ids[r.memory_id] == 1
                  and _identifier(r.entry_trade_id) and _identifier(r.exit_trade_id)
                  and references[r.entry_trade_id] == references[r.exit_trade_id] == 1}
    if not candidates:
        return []
    orders = [o for o in storage.load_trades() if isinstance(o, ExecutionOrder)]
    counts = Counter(o.trade_id for o in orders if _identifier(o.trade_id))
    fills = [o for o in orders if o.symbol == symbol and o.status == OrderStatus.FILLED]
    results = []
    for buy, sell in zip(fills, fills[1:]):
        if not (_identifier(buy.trade_id) and _identifier(sell.trade_id)
                and counts[buy.trade_id] == counts[sell.trade_id] == 1):
            continue
        record = candidates.get(buy.trade_id)
        if record is None or record.exit_trade_id != sell.trade_id:
            continue
        verified = _outcome(record, buy, sell, now)
        if verified:
            results.append(verified)
    return sorted(results, key=lambda item: (datetime.fromisoformat(item["closed_at"]), item["exit_id"]))


def experience(rows):
    """Bound model context to verified outcomes, without IDs or free-form notes."""
    if not rows:
        return {"closed": 0}
    family = rows[-1]["family"]
    peers = [row for row in rows if row["family"] == family]
    return dict(closed=len(rows), wins=sum(r["net"] > 0 for r in rows),
                losses=sum(r["net"] < 0 for r in rows),
                net_usdt=round(fsum(r["net"] for r in rows), 4),
                latest_family=family, latest_net_usdt=rows[-1]["net"],
                family_closed=len(peers), family_net_usdt=round(fsum(r["net"] for r in peers), 4))


def describe_experience(stats):
    if not stats["closed"]:
        return "No verified closed paper trades available for learning."
    return (f"Verified paper trades · {stats['closed']} closed, {stats['wins']} wins, "
            f"{stats['losses']} losses, net {stats['net_usdt']:+.4f} USDT after fees. "
            f"Latest close {stats['latest_net_usdt']:+.4f} USDT. "
            f"{stats['latest_family']} · {stats['family_closed']} closed, "
            f"net {stats['family_net_usdt']:+.4f} USDT.")
