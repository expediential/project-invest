"""Prospective, non-overlapping alternative-decision evidence. Never submits orders."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from math import floor, isfinite, sqrt
from pathlib import Path
import sqlite3
from statistics import fmean, stdev

from project_invest.domain.candle_witness import CHILD_INTERVALS, reconcile_binance_candle
from project_invest.domain.instruments import HistoricalBar, RESOLUTIONS
from project_invest.domain.models import Candle, StrategyGenome, SignalAction, utc_now
from project_invest.services.strategy_catalog import catalog_genomes

METHOD = "prospective-exposure-v1"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def serialized_record(value):
    encoded = canonical(value)
    return encoded, hashlib.sha256(encoded.encode()).hexdigest()


class DecisionEvidence:
    def __init__(self, root: Path, *, horizon=6, fee_bps=3, slippage_bps=8, min_samples=8):
        if not 1 <= horizon <= 48 or min_samples < 4:
            raise ValueError("Evidence horizon or sample floor is out of bounds")
        if not all(isfinite(x) and 0 <= x <= 1000 for x in (fee_bps, slippage_bps)):
            raise ValueError("Evidence costs must be finite, nonnegative and bounded")
        self.horizon, self.fee_bps, self.slippage_bps = horizon, fee_bps, slippage_bps
        self.min_samples = min_samples
        self.implementation = hashlib.sha256(b"".join((Path(__file__).parent/name).read_bytes().replace(b"\r\n",b"\n")
            for name in ("decision_evidence.py","strategy_library.py","strategy_signals.py","../domain/candle_witness.py"))).hexdigest()
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "decisions.sqlite"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS episodes (
                    id TEXT PRIMARY KEY, symbol TEXT NOT NULL, interval TEXT NOT NULL,
                    scope TEXT NOT NULL, regime TEXT NOT NULL, created_at TEXT NOT NULL,
                    payload TEXT NOT NULL, digest TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending', resolved_at TEXT,
                    outcome TEXT, outcome_digest TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON episodes(symbol, interval)
                    WHERE state = 'pending';
                CREATE INDEX IF NOT EXISTS learning_scope ON episodes(symbol,scope,regime,state,resolved_at);
                CREATE INDEX IF NOT EXISTS admission_history ON episodes(symbol,interval,resolved_at);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def scope(self, interval, source):
        return fingerprint({"method": METHOD, "interval": interval, "source": source,
            "horizon": self.horizon, "fee_bps": self.fee_bps, "slippage_bps": self.slippage_bps,
            "implementation": self.implementation})

    @staticmethod
    def time(value):
        if value.utcoffset() is None:
            raise ValueError("Evidence clock requires a timezone")
        return value.astimezone(timezone.utc)

    @staticmethod
    def validate_bars(symbol, candles):
        if not candles:
            raise ValueError("Evidence requires market observations")
        if any(bar.symbol != symbol or bar.timestamp.utcoffset() is None or
               not all(isfinite(v) and v > 0 for v in (bar.open, bar.high, bar.low, bar.close)) or
               bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close) or
               not isfinite(bar.volume) or bar.volume < 0
               for bar in candles):
            raise ValueError("Invalid evidence market observations")
        if any(a.timestamp >= b.timestamp for a, b in zip(candles, candles[1:])):
            raise ValueError("Evidence candles must be unique and ordered")
        if len({bar.data_source for bar in candles}) != 1:
            raise ValueError("Mixed evidence sources are not permitted")

    @staticmethod
    def checked(row):
        payload = json.loads(row["payload"])
        if fingerprint(payload) != row["digest"]:
            raise ValueError("Decision evidence checksum mismatch")
        if any(row[key] != payload[key] for key in ("symbol","interval","regime","created_at")):
            raise ValueError("Decision evidence index mismatch")
        decision_time = DecisionEvidence.time(datetime.fromisoformat(payload["decision_candle"]))
        identity = fingerprint({"method": payload["method"], "symbol": payload["symbol"],
                                "interval": payload["interval"], "candle": decision_time.isoformat()})
        if identity != row["id"]:
            raise ValueError("Decision evidence identity mismatch")
        expected_scope = fingerprint({key:payload[key] for key in
            ("method","interval","source","horizon","fee_bps","slippage_bps","implementation")})
        if expected_scope != row["scope"]:
            raise ValueError("Decision evidence scope mismatch")
        outcome = json.loads(row["outcome"]) if row["outcome"] else None
        if row["state"] == "pending":
            if any(row[key] is not None for key in ("outcome", "outcome_digest", "resolved_at")):
                raise ValueError("Pending evidence state mismatch")
        elif row["state"] not in {"resolved", "excluded"} or outcome is None:
            raise ValueError("Terminal evidence state mismatch")
        if outcome is not None and fingerprint(outcome) != row["outcome_digest"]:
            raise ValueError("Outcome evidence checksum mismatch")
        if outcome is not None and (outcome["resolved_at"] != row["resolved_at"] or outcome["state"] != row["state"]):
            raise ValueError("Outcome evidence index mismatch")
        return payload, outcome

    def capture(self, symbol, interval, candles, regime, selected, has_position, engine,
                evaluations=(), promotion_gate=None, now=None):
        observed_at = self.time(now or utc_now())
        step = RESOLUTIONS[interval]
        self.validate_bars(symbol, candles)
        if selected.symbol != symbol or self.time(selected.timestamp) > observed_at:
            raise ValueError("Selected decision must exist at capture time for this instrument")
        if candles[-1].timestamp + timedelta(seconds=step) > observed_at:
            raise ValueError("Unfinished candles cannot create decision evidence")
        if observed_at - candles[-1].timestamp > timedelta(seconds=step*3):
            return None
        source = candles[-1].data_source
        if source == "binance_public_spot" and interval in CHILD_INTERVALS and candles[-1].witness is None:
            raise ValueError("Missing Binance decision-candle witness")
        identity = fingerprint({"method": METHOD, "symbol": symbol, "interval": interval,
                                "candle": self.time(candles[-1].timestamp).isoformat()})
        blocked = """SELECT 1 FROM episodes WHERE id=?
                     UNION ALL SELECT 1 FROM episodes WHERE symbol=? AND interval=? AND state='pending'
                     UNION ALL SELECT 1 FROM episodes WHERE symbol=? AND interval=? AND resolved_at>?
                     LIMIT 1"""
        keys = (identity, symbol, interval, symbol, interval, observed_at.isoformat())
        with self.connect() as db:
            if db.execute(blocked, keys).fetchone():
                return None

        # One candidate per family. Prefer the highest-ranked current research
        # candidate, retaining its approval status; catalog seeds fill gaps.
        candidates = {g.family.value: (g, False) for g in catalog_genomes()}
        seen = set()
        for evaluation in sorted(evaluations, key=lambda e: e.score, reverse=True):
            family = evaluation.genome.family.value
            if family not in seen:
                candidates[family] = (evaluation.genome, bool(promotion_gate and promotion_gate.assess(evaluation).approved))
                seen.add(family)
        frozen = []
        input_window = candles[-max(engine.required_bars(g) for g, _ in candidates.values()):]
        for family, (genome, approved) in sorted(candidates.items()):
            signal = engine.generate_signal(genome, input_window, has_position=has_position)
            exposure = int(signal.action == SignalAction.BUY or (has_position and signal.action == SignalAction.HOLD))
            frozen.append({"family": family, "genome": genome.model_dump(mode="json"),
                "action": signal.action.value, "reason": signal.reason, "exposure": exposure,
                "confidence": signal.confidence,
                "research_approved_at_capture": approved})
        inputs = [bar.model_dump(mode="json") for bar in input_window]
        input_hash = fingerprint(inputs)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(blocked, keys).fetchone():
                return None
            # Re-read the live clock after calculation and any wait for the writer.
            admitted_at = self.time(now or utc_now())
            elapsed = admitted_at - candles[-1].timestamp
            if admitted_at < observed_at or elapsed > timedelta(seconds=step*3):
                return None
            # First grid boundary strictly after the admission clock sample.
            periods = floor(elapsed.total_seconds()/step)+1
            entry_at = candles[-1].timestamp + timedelta(seconds=periods*step)
            payload = {"method": METHOD, "symbol": symbol, "interval": interval,
                "source": source, "regime": regime, "created_at": admitted_at.isoformat(),
                "decision_candle": candles[-1].timestamp.isoformat(), "entry_at": entry_at.isoformat(),
                "horizon": self.horizon, "fee_bps": self.fee_bps, "slippage_bps": self.slippage_bps,
                "selected": selected.model_dump(mode="json"), "has_position": has_position,
                "candidates": frozen, "implementation": self.implementation,
                "input_hash": input_hash, "inputs": inputs, "input_bars": len(inputs)}
            db.execute("INSERT INTO episodes(id,symbol,interval,scope,regime,created_at,payload,digest) VALUES(?,?,?,?,?,?,?,?)",
                (identity, symbol, interval, self.scope(interval,source), regime, admitted_at.isoformat(), *serialized_record(payload)))
        return identity

    def settle(self, symbol, interval, candles, now=None):
        now = self.time(now or utc_now())
        self.validate_bars(symbol, candles)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM episodes WHERE symbol=? AND interval=? AND state='pending'", (symbol,interval)).fetchone()
            if row is None:
                return None
            payload, _ = self.checked(row)
            step = RESOLUTIONS[interval]
            entry_at = datetime.fromisoformat(payload["entry_at"])
            due_at = entry_at + timedelta(seconds=step*payload["horizon"])
            if now < due_at or candles[-1].timestamp + timedelta(seconds=step) < due_at:
                return None
            lookup = {b.timestamp: b for b in candles}
            window = [lookup.get(entry_at+timedelta(seconds=step*i)) for i in range(payload["horizon"])]
            state = "resolved"
            if (any(b is None for b in window) or payload["source"] != candles[-1].data_source
                    or payload["implementation"] != self.implementation):
                state = "excluded"
                outcome = {"reason": "Missing expected candles, changed provider or changed implementation; excluded from learning.", "due_at": due_at.isoformat()}
            else:
                fee, slip = payload["fee_bps"]/10000, payload["slippage_bps"]/10000
                # Equal-notional hypothetical exposure, liquidated at the horizon.
                # Not an execution replay: no stops, impact, sizing or portfolio state.
                net = window[-1].close*(1-slip)*(1-fee)/(window[0].open*(1+slip)*(1+fee))-1
                stress = window[-1].close*(1-2*slip)*(1-2*fee)/(window[0].open*(1+2*slip)*(1+2*fee))-1
                selected_exposure = int(payload["selected"]["action"] == "BUY" or
                    (payload["has_position"] and payload["selected"]["action"] == "HOLD"))
                outcomes = [{"family": c["family"], "action": c["action"],
                    "net_return": net*c["exposure"], "stress_return": stress*c["exposure"],
                    "advantage_vs_selected": net*(c["exposure"]-selected_exposure),
                    "exposure": c["exposure"]} for c in payload["candidates"]]
                outcome = {"due_at": due_at.isoformat(), "entry_price": window[0].open,
                    "exit_price": window[-1].close, "cash_return": 0.0, "candidates": outcomes,
                    "selected_return": net*selected_exposure,
                    "observations": [b.model_dump(mode="json") for b in window]}
            outcome.update({"resolved_at":now.isoformat(),"state":state})
            db.execute("UPDATE episodes SET state=?,resolved_at=?,outcome=?,outcome_digest=? WHERE id=? AND state='pending'",
                (state, now.isoformat(), *serialized_record(outcome), row["id"]))
            return state

    def learning(self, symbol, interval, source, regime, as_of=None):
        as_of = self.time(as_of or utc_now())
        with self.connect() as db:
            rows = db.execute("SELECT * FROM episodes WHERE symbol=? AND scope=? AND regime=? AND state='resolved' AND resolved_at<=? ORDER BY resolved_at DESC LIMIT 200",
                (symbol,self.scope(interval,source),regime,as_of.isoformat())).fetchall()
        by_family = {}
        for row in rows:
            payload, outcome = self.checked(row)
            if datetime.fromisoformat(outcome["due_at"]) > as_of or datetime.fromisoformat(payload["created_at"]) >= as_of:
                continue
            for candidate in outcome["candidates"]:
                by_family.setdefault(candidate["family"], []).append(candidate)
        families, bias = [], {}
        for family, values in sorted(by_family.items()):
            # Cash-like decisions are observations, not evidence of profitable entry.
            active = [v for v in values if v["exposure"]]
            returns = [v["net_return"] for v in active]
            n = len(returns)
            mean = fmean(returns) if n else 0
            uncertainty = 2*stdev(returns)/sqrt(n) if n > 1 else abs(mean)
            conservative = max(0, mean-uncertainty) if mean > 0 else min(0, mean+uncertainty)
            stress_mean = fmean(v["stress_return"] for v in active) if active else 0
            adjustment = max(-.05, min(.05, conservative*n/(n+20))) if n >= self.min_samples else 0
            if adjustment > 0 and stress_mean <= 0:
                adjustment = 0
            bias[family] = adjustment
            families.append({"family": family, "observations": len(values), "active_samples": n,
                "mean_net_return": mean, "stress_mean_return": stress_mean, "adjustment": adjustment,
                "state": "warming_up" if n < self.min_samples else "evidence_available"})
        return {"bias": bias, "families": families, "minimum_active_samples": self.min_samples,
                "note": "Prospective exposure evidence, not causal profit estimates or a calibrated confidence interval."}

    def replay(self, episode_id, engine):
        with self.connect() as db:
            row = db.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        if row is None:
            raise KeyError("Unknown evidence record")
        payload, _ = self.checked(row)
        if payload["implementation"] != self.implementation:
            raise ValueError("Replay requires the recorded implementation")
        if fingerprint(payload["inputs"]) != payload["input_hash"]:
            raise ValueError("Input evidence checksum mismatch")
        candles = [Candle.model_validate(value) for value in payload["inputs"]]
        last = candles[-1]
        witness_digest = None
        if last.witness is not None:
            interval = payload["interval"]
            if last.data_source != "binance_public_spot" or CHILD_INTERVALS.get(interval) != last.witness.child_interval:
                raise ValueError("Invalid candle witness source or interval")
            parent = HistoricalBar(open_time=last.timestamp, available_at=last.timestamp+timedelta(seconds=RESOLUTIONS[interval]),
                                   open=last.open, high=last.high, low=last.low, close=last.close, volume=last.volume)
            checked = reconcile_binance_candle(payload["symbol"], interval, parent, last.witness.observations)
            if checked.digest != last.witness.digest:
                raise ValueError("Candle witness digest mismatch")
            witness_digest = checked.digest
        comparisons = []
        for candidate in payload["candidates"]:
            signal = engine.generate_signal(StrategyGenome.model_validate(candidate["genome"]), candles,
                has_position=payload["has_position"])
            comparisons.append({"family": candidate["family"], "recorded": candidate["action"],
                "replayed": signal.action.value, "matched": signal.action.value == candidate["action"]
                and signal.reason == candidate["reason"] and signal.confidence == candidate["confidence"]})
        return {"id":episode_id,"input_hash":payload["input_hash"],"implementation":payload["implementation"],
                "matched":all(c["matched"] for c in comparisons),"comparisons":comparisons,
                "verified_candle_witness": witness_digest}

    def overview(self, limit=12):
        with self.connect() as db:
            counts = dict(db.execute("SELECT state,COUNT(*) FROM episodes GROUP BY state").fetchall())
            rows = db.execute("SELECT * FROM episodes ORDER BY created_at DESC LIMIT ?", (max(1,min(50,limit)),)).fetchall()
        items = []
        for row in rows:
            payload, outcome = self.checked(row)
            items.append({"id": row["id"], "state": row["state"], "decision_hash": row["digest"],
                "decision": payload, "outcome": outcome})
        return {"method": METHOD, "counts": counts, "episodes": items,
                "note": "Hypothetical alternatives recorded before future prices; never orders or portfolio profit."}
