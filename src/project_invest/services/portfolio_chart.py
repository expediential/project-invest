"""Window-relative risk statistics and a bounded projection of saved paper marks."""
import hashlib
import json
from datetime import datetime, timezone
from itertools import groupby
from math import isfinite

from pydantic import BaseModel

from project_invest.domain.models import PortfolioHistorySnapshot


class ChartPoint(BaseModel):
    snapshot_id: str
    captured_at: datetime
    equity: float
    drawdown_pct: float | None
    segment: int


class PortfolioChart(BaseModel):
    currency: str
    source_digest: str
    observed_count: int
    gap_seconds: int
    max_drawdown_pct: float | None
    peak_id: str | None
    trough_id: str | None
    points: list[ChartPoint]


def portfolio_chart(rows: list[PortfolioHistorySnapshot], currency: str,
                    max_points: int, gap_seconds: int) -> PortfolioChart:
    if max_points < 8 or gap_seconds <= 0:
        raise ValueError("Invalid chart budget or gap threshold")
    if any(not isfinite(r.total_equity) or r.captured_at.utcoffset() is None for r in rows):
        raise ValueError("Invalid accounting observation")
    rows = sorted(rows, key=lambda r: (r.captured_at, r.snapshot_id))
    # Fingerprint the ordered inputs to the risk calculation, including unplotted marks.
    source = hashlib.sha256(b"project-invest/portfolio-equity/v1\n")
    selected = set()
    peak = worst_peak = worst_trough = 0
    worst = None
    drawdowns = []
    segments = []
    segment = 0
    for i, row in enumerate(rows):
        capture_utc = row.captured_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
        record = [row.snapshot_id, capture_utc, float(row.total_equity).hex()]
        source.update(json.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")
        if i and (row.captured_at - rows[i-1].captured_at).total_seconds() > gap_seconds:
            segment += 1
        segments.append(segment)
        if row.total_equity > rows[peak].total_equity:
            peak = i
        high = rows[peak].total_equity
        loss = (1 - row.total_equity / high) * 100 if high > 0 else None
        if loss is not None and not isfinite(loss):
            raise ValueError("Drawdown exceeds the supported numeric range")
        drawdowns.append(loss)
        if loss is not None and (worst is None or loss > worst):
            worst, worst_peak, worst_trough = loss, peak, i

    if len(rows) <= max_points:
        selected.update(range(len(rows)))
    else:
        selected.update((0, len(rows)-1, worst_peak, worst_trough))
        # Reserve four anchors, then keep the equity extremes in each time bucket.
        buckets = (max_points - 4) // 2
        duration = (rows[-1].captured_at - rows[0].captured_at).total_seconds()

        def bucket(i):
            if duration == 0:
                return i * buckets // len(rows)
            elapsed = (rows[i].captured_at - rows[0].captured_at).total_seconds()
            return min(buckets-1, int(elapsed / duration * buckets))

        for _, indices in groupby(range(len(rows)), bucket):
            group = list(indices)
            selected.add(min(group, key=lambda i: rows[i].total_equity))
            selected.add(max(group, key=lambda i: rows[i].total_equity))
    return PortfolioChart(currency=currency, source_digest="sha256:" + source.hexdigest(),
        observed_count=len(rows), gap_seconds=gap_seconds,
        max_drawdown_pct=worst, peak_id=rows[worst_peak].snapshot_id if worst else None,
        trough_id=rows[worst_trough].snapshot_id if worst else None,
        points=[ChartPoint(snapshot_id=rows[i].snapshot_id, captured_at=rows[i].captured_at,
            equity=rows[i].total_equity, drawdown_pct=drawdowns[i], segment=segments[i])
            for i in sorted(selected)])
