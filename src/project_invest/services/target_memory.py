"""Persistent forward checks, isolated from order execution and research jobs."""
import asyncio
from contextlib import closing, suppress
from datetime import datetime, timezone
import json
import logging
from math import exp
import sqlite3
from uuid import uuid4

from project_invest.domain.clock import utc_now
from project_invest.providers.base import MarketDataProviderError

LOG = logging.getLogger(__name__)
MODEL = "range-v1"
WARMUP = 20
TRIAL = 10


def calibrate(p, rows):
    """Use past errors to learn a bounded offset in log odds, tested before use."""
    n = len(rows)
    tests = [r for r in rows if r["candidate"] is not None]
    info = {"samples": n, "trials": len(tests), "base_probability": p,
            "warmup": WARMUP, "trial_minimum": TRIAL, "state": "collecting"}
    if n < WARMUP:
        return p, None, info
    # One regularized logistic intercept step. Keep the mapping monotone and
    # limit the change to at most five percentage points, less near 0 or 1.
    residual = sum(r["hit"] - r["base"] for r in rows)
    curvature = sum(r["base"] * (1 - r["base"]) for r in rows)
    offset = max(-.2, min(.2, residual / (20 + curvature)))
    candidate = p / (p + (1 - p) * exp(-offset))
    info["state"] = "testing"
    if len(tests) >= TRIAL:
        for field in ("base", "candidate"):
            info[field + "_brier"] = sum((r[field] - r["hit"])**2 for r in tests) / len(tests)
        if info["candidate_brier"] < info["base_brier"]:
            info["state"] = "active"
            return candidate, candidate, info
        info["state"] = "base_better"
    return p, candidate, info


def _utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)


class TargetMemory:
    def __init__(self, root, provider):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "target-checks.sqlite3"
        self.provider = provider
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS forecasts (
                    id TEXT PRIMARY KEY, model TEXT, symbol TEXT, minutes INTEGER, upward INTEGER,
                    reference_at TEXT, reference REAL, target REAL, start INTEGER, deadline INTEGER,
                    base REAL, candidate REAL, probability REAL, eligible INTEGER, learning TEXT,
                    hit INTEGER, low REAL, high REAL, resolved REAL, retry_at REAL DEFAULT 0,
                    UNIQUE(model, symbol, minutes, reference_at, target)
                );
                CREATE INDEX IF NOT EXISTS due ON forecasts(hit, retry_at, deadline);
                CREATE INDEX IF NOT EXISTS cohort ON forecasts(model, symbol, minutes, upward, eligible, start);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        return db

    def record(self, result, market_offset=0):
        if result["forecast_method"] == "already_reached":
            return result
        symbol, minutes = result["symbol"], result["horizon_minutes"]
        ref, target = result["reference_price"], result["target"]
        stamp = result["reference_at"]
        cohort = MODEL, symbol, minutes, int(target > ref)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            host_time = utc_now().timestamp()
            now = host_time + market_offset
            start = int(max(host_time, now, stamp.timestamp())) + 1
            if not -1 <= now - stamp.timestamp() <= 15:
                raise MarketDataProviderError("Refresh the Binance starting trade.")
            old = db.execute("""SELECT * FROM forecasts WHERE model=? AND symbol=? AND minutes=?
                                AND reference_at=? AND target=?""",
                             (MODEL, symbol, minutes, stamp.isoformat(), target)).fetchone()
            if old:
                return self._response(result, old)
            if db.execute("SELECT count(*) FROM forecasts WHERE hit IS NULL").fetchone()[0] >= 256:
                raise MarketDataProviderError("Too many pending target checks. Try later.")
            rows = db.execute("""SELECT base, candidate, hit FROM forecasts
                WHERE model=? AND symbol=? AND minutes=? AND upward=? AND eligible=1
                AND resolved<=? AND deadline<=? ORDER BY start DESC LIMIT 200""", (*cohort, host_time, now)).fetchall()
            eligible = not db.execute("""SELECT 1 FROM forecasts WHERE model=? AND symbol=? AND minutes=?
                AND upward=? AND eligible=1 AND deadline>? LIMIT 1""", (*cohort, start)).fetchone()
            base = result["forecast_probability"]
            probability, candidate, info = calibrate(base, rows)
            key = str(uuid4())
            db.execute("""INSERT INTO forecasts
                (id,model,symbol,minutes,upward,reference_at,reference,target,start,deadline,base,candidate,probability,eligible,learning)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (key, *cohort, stamp.isoformat(), ref, target, start, start + minutes*60,
                        base, candidate, probability, eligible, json.dumps({**info, "eligible": eligible})))
            row = db.execute("SELECT * FROM forecasts WHERE id=?", (key,)).fetchone()
            return self._response(result, row)

    @staticmethod
    def _response(result, row):
        return {**result, "forecast_id": row["id"], "forecast_at": _utc(row["start"]),
                "learning": json.loads(row["learning"]),
                "expires_at": _utc(row["deadline"]), "forecast_probability": row["probability"],
                "forecast_miss_probability": 1 - row["probability"]}

    def outcome(self, key):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM forecasts WHERE id=?", (key,)).fetchone()
        if row is None:
            return None
        return {"forecast_id": key, "symbol": row["symbol"], "target": row["target"],
                "horizon_minutes": row["minutes"], "forecast_probability": row["probability"],
                "expires_at": _utc(row["deadline"]), "low": row["low"], "high": row["high"],
                "hit": None if row["hit"] is None else bool(row["hit"]), "eligible": bool(row["eligible"])}

    def _due(self):
        now = utc_now().timestamp()
        with closing(self.connect()) as db:
            return db.execute("""SELECT DISTINCT symbol, start, deadline FROM forecasts
                WHERE hit IS NULL AND deadline<=? AND retry_at<=? ORDER BY deadline LIMIT 6""",
                              (now - 2, now)).fetchall()

    def _finish(self, group, extremes):
        now = utc_now().timestamp()
        with closing(self.connect()) as db, db:
            if extremes is None:
                db.execute("""UPDATE forecasts SET retry_at=? WHERE symbol=? AND start=?
                           AND deadline=? AND hit IS NULL""", (now + 60, *group))
                return
            low, high = extremes
            db.execute("""UPDATE forecasts SET low=?, high=?, resolved=?,
                       hit=CASE WHEN upward THEN target<=? ELSE target>=? END
                       WHERE symbol=? AND start=? AND deadline=? AND hit IS NULL""",
                       (low, high, now, high, low, *group))

    async def settle(self):
        for group in await asyncio.to_thread(self._due):
            symbol, start, end = group
            try:
                extremes = await asyncio.wait_for(
                    self.provider.target_extremes(symbol, _utc(start), _utc(end)), timeout=35)
            except Exception:
                LOG.warning("Target verification deferred for %s at %s", symbol, start, exc_info=True)
                extremes = None
            await asyncio.to_thread(self._finish, group, extremes)

    async def run(self):
        while True:
            try:
                await self.settle()
            except sqlite3.Error:
                LOG.exception("Cannot update price target history")
            await asyncio.sleep(10)

    async def stop(self, task):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
