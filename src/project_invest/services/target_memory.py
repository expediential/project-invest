"""Persistent forward checks, isolated from order execution and research jobs."""
import asyncio
from contextlib import closing, suppress
from datetime import datetime, timezone
import json
import logging
from math import exp
import sqlite3
from statistics import stdev
from uuid import uuid4

from project_invest.domain.clock import utc_now
from project_invest.providers.base import MarketDataProviderError

LOG = logging.getLogger(__name__)
MODEL = "range-v1"
CLOSE = "close-v1"
DIRECTION = "close-direction-v2"
WARMUP = 20
TRIAL = 10


def calibrate(p, rows, *, direction=False):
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
        # Near 50/50, tiny apparent improvements often reverse out of sample.
        # Require the paired improvement to exceed two standard errors as
        # a noise guard, not as a formal test of independent returns.
        margin = 0
        if direction:
            differences = [(r["base"]-r["hit"])**2 - (r["candidate"]-r["hit"])**2 for r in tests]
            margin = 2 * stdev(differences) / len(tests)**.5
        if (info["candidate_brier"] + margin < info["base_brier"]
                and (not direction or info["candidate_brier"] < .25)):
            info["state"] = "active"
            return candidate, candidate, info
        info["state"] = "uncertain" if direction else "base_better"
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

            columns = {r["name"] for r in db.execute("PRAGMA table_info(forecasts)")}
            if "automatic" not in columns:
                db.execute("ALTER TABLE forecasts ADD COLUMN automatic INTEGER DEFAULT 0")
            if "final_price" not in columns:
                db.execute("ALTER TABLE forecasts ADD COLUMN final_price REAL")
            db.execute("CREATE INDEX IF NOT EXISTS automatic_due ON forecasts(automatic, symbol, start)")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        return db

    def record(self, result, market_offset=0):
        if result["forecast_method"] == "already_reached":
            return result
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._insert(db, result, market_offset)

    def record_batch(self, results, market_offset):
        """Save all events at one origin or none, including across concurrent restarts."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = self._latest(db, results[0]["symbol"])
            now = utc_now().timestamp()
            if previous and previous - max(now, now + market_offset) > 10:
                return []
            start = max(previous, int(max(now, now + market_offset, results[0]["reference_at"].timestamp())) + 1)
            return [self._insert(db, result, market_offset, automatic_start=start) for result in results]

    def _insert(self, db, result, market_offset, automatic_start=None):
        symbol, minutes = result["symbol"], result["horizon_minutes"]
        ref, target = result["reference_price"], result["target"]
        stamp = result["reference_at"]
        closing_price = result.get("mode") == "close"
        model = CLOSE if closing_price else MODEL
        if result["forecast_method"] == "prior_direction":
            model = DIRECTION
        if result.get("start_at") is not None:
            # Minute-resolution delayed forecasts have a different event distribution.
            model += f"-delay-{result['lead_minutes']}"
        cohort = model, symbol, minutes, int(closing_price or target >= ref)
        host_time = utc_now().timestamp()
        now = host_time + market_offset
        start = automatic_start or int(max(host_time, now, stamp.timestamp())) + 1
        if result.get("start_at") is not None:
            start = int(result["start_at"].timestamp())
            if start <= max(host_time, now):
                raise MarketDataProviderError("The selected window has started. Choose a later start.")
        if not -1 <= now - stamp.timestamp() <= 15 or start <= max(host_time, now):
            raise MarketDataProviderError("Refresh the Binance starting trade.")
        old = db.execute("""SELECT * FROM forecasts WHERE model=? AND symbol=? AND minutes=?
                            AND reference_at=? AND target=?""",
                         (model, symbol, minutes, stamp.isoformat(), target)).fetchone()
        if old:
            if automatic_start is not None:
                raise MarketDataProviderError("Starting trade already checked. Waiting for another trade.")
            return self._response(result, old)
        if db.execute("SELECT count(*) FROM forecasts WHERE hit IS NULL").fetchone()[0] >= 256:
            raise MarketDataProviderError("Too many pending target checks. Try later.")
        rows = db.execute("""SELECT base, candidate, hit FROM forecasts
            WHERE model=? AND symbol=? AND minutes=? AND upward=? AND eligible=1
            AND resolved<=? AND deadline<=? ORDER BY start DESC LIMIT 200""", (*cohort, host_time, now)).fetchall()
        eligible = not db.execute("""SELECT 1 FROM forecasts WHERE model=? AND symbol=? AND minutes=?
            AND upward=? AND eligible=1 AND deadline>? AND start<? LIMIT 1""",
                                  (*cohort, start, start + minutes * 60)).fetchone()
        base = result["forecast_probability"]
        probability, candidate, info = calibrate(base, rows, direction=model == DIRECTION)
        key = str(uuid4())
        db.execute("""INSERT INTO forecasts
            (id,model,symbol,minutes,upward,reference_at,reference,target,start,deadline,base,candidate,probability,eligible,learning,automatic)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (key, *cohort, stamp.isoformat(), ref, target, start, start + minutes*60,
                    base, candidate, probability, eligible, json.dumps({**info, "eligible": eligible}), automatic_start is not None))
        row = db.execute("SELECT * FROM forecasts WHERE id=?", (key,)).fetchone()
        return self._response(result, row)

    @staticmethod
    def _response(result, row):
        return {**result, "forecast_id": row["id"], "forecast_at": _utc(row["start"]),
                "learning": json.loads(row["learning"]),
                "expires_at": _utc(row["deadline"]), "forecast_probability": row["probability"],
                "forecast_miss_probability": 1 - row["probability"]}

    @staticmethod
    def _latest(db, symbol):
        row = db.execute("""SELECT deadline FROM forecasts WHERE automatic=1 AND symbol=?
                          ORDER BY start DESC LIMIT 1""", (symbol,)).fetchone()
        return row[0] if row else 0

    def latest(self, symbol):
        with closing(self.connect()) as db:
            return self._latest(db, symbol)

    def summary(self, symbols):
        result = []
        with closing(self.connect()) as db:
            for symbol in symbols:
                latest = self._latest(db, symbol)
                events = []
                for row in db.execute("""SELECT * FROM forecasts WHERE automatic=1 AND symbol=? AND start=?
                                       ORDER BY target""", (symbol, latest - 300)):
                    events.append({"event": "close" if row["model"].startswith("close-") else "upper" if row["upward"] else "lower",
                                   "probability": row["probability"], "target": row["target"],
                                   "learning": json.loads(row["learning"]), "hit": row["hit"]})
                scores = db.execute("""SELECT count(*) AS checks, avg((probability-hit)*(probability-hit)) AS brier
                    FROM (SELECT hit, probability FROM forecasts WHERE automatic=1 AND symbol=? AND model LIKE 'close-%'
                    AND hit IS NOT NULL ORDER BY start DESC LIMIT 200)""", (symbol,)).fetchone()
                last = db.execute("""SELECT target, probability, hit, final_price, deadline FROM forecasts
                    WHERE automatic=1 AND symbol=? AND model LIKE 'close-%' AND hit IS NOT NULL
                    ORDER BY start DESC LIMIT 1""", (symbol,)).fetchone()
                result.append({"symbol": symbol, "events": events, "expires_at": _utc(latest) if latest else None,
                               "last_result": {**dict(last), "deadline": _utc(last["deadline"])} if last else None,
                               "starts_at": _utc(latest-300) if latest else None, **dict(scores)})
        return result

    def outcome(self, key):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM forecasts WHERE id=?", (key,)).fetchone()
        if row is None:
            return None
        return {"forecast_id": key, "symbol": row["symbol"], "target": row["target"],
                "mode": "close" if row["model"].startswith("close-") else "touch",
                "final_price": row["final_price"], "reference_price": row["reference"],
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
            low, high, final = extremes
            db.execute("""UPDATE forecasts SET low=?, high=?, final_price=?, resolved=?,
                       hit=CASE WHEN model LIKE ? THEN target<=? WHEN upward THEN target<=? ELSE target>=? END
                       WHERE symbol=? AND start=? AND deadline=? AND hit IS NULL""",
                       (low, high, final, now, "close-%", final, high, low, *group))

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
