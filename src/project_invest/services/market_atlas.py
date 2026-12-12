"""Local indexed history cache. Network ingestion runs only inside a queued job."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, model_validator

from project_invest.domain.clock import utc_now
from project_invest.domain.instruments import HistoricalBar, Instrument, RESOLUTIONS
from project_invest.providers.binance import BinanceSpotProvider


class IngestionSpec(BaseModel, extra="forbid"):
    pair: str = "BTC/USDT"
    interval: str = "1h"
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def check_range(self):
        self.pair = self.pair.upper().strip()
        if not re.fullmatch(r"[A-Z0-9]{2,20}/[A-Z0-9]{2,20}", self.pair):
            raise ValueError("Use a spot pair such as BTC/USDT")
        if self.interval not in RESOLUTIONS:
            raise ValueError("Unsupported resolution")
        self.start = self.start.astimezone(timezone.utc)
        self.end = self.end.astimezone(timezone.utc)
        duration = (self.end - self.start).total_seconds()
        if duration <= 0 or duration / RESOLUTIONS[self.interval] > 10000:
            raise ValueError("Request must contain between 1 and 10,000 intervals")
        if any(t.timestamp() % RESOLUTIONS[self.interval] for t in (self.start, self.end)):
            raise ValueError("Range boundaries must align to UTC candle boundaries")
        return self


class MarketAtlas:
    def __init__(self, root: Path, provider=None):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "atlas.sqlite3"
        self.provider = provider or BinanceSpotProvider()
        with self.connection() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] > 1:
                raise ValueError("Atlas database was created by a newer schema version")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS instruments (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS bars (
                    instrument TEXT, interval TEXT, opened INTEGER, payload TEXT NOT NULL,
                    PRIMARY KEY (instrument, interval, opened));
                CREATE TABLE IF NOT EXISTS datasets (fingerprint TEXT PRIMARY KEY, payload TEXT NOT NULL);
                PRAGMA user_version=1;
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def instruments(self) -> list[Instrument]:
        with self.connection() as db:
            return [Instrument.model_validate_json(row[0]) for row in db.execute("SELECT payload FROM instruments ORDER BY id")]

    def bars(self, instrument: str, interval: str, limit: int = 1000) -> list[HistoricalBar]:
        with self.connection() as db:
            rows = db.execute("SELECT payload FROM bars WHERE instrument=? AND interval=? ORDER BY opened DESC LIMIT ?",
                              (instrument, interval, limit)).fetchall()
        return [HistoricalBar.model_validate_json(row[0]) for row in reversed(rows)]

    def dataset(self, fingerprint: str):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM datasets WHERE fingerprint=?", (fingerprint,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_dataset(self, manifest: dict) -> str:
        payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False)
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        with self.connection() as db:
            db.execute("INSERT OR IGNORE INTO datasets VALUES (?,?)", (fingerprint, payload))
        return fingerprint

    def datasets(self, limit: int = 100) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("""
                SELECT fingerprint, json_extract(payload, '$.instrument'), json_extract(payload, '$.specification'),
                       json_array_length(payload, '$.bars'), json_extract(payload, '$.bars[0].open_time'),
                       json_extract(payload, '$.bars[#-1].available_at')
                FROM datasets WHERE json_array_length(payload, '$.bars') > 0
                ORDER BY rowid DESC LIMIT ?""", (limit,)).fetchall()
        return [{"fingerprint": key, "instrument": json.loads(instrument), "specification": json.loads(spec),
                 "bar_count": count, "first_open": first, "last_available": last}
                for key, instrument, spec, count, first, last in rows]

    async def ingest(self, specification: dict) -> str:
        spec = IngestionSpec.model_validate(specification)
        identity = f"BINANCE:SPOT:{spec.pair}"
        step = RESOLUTIONS[spec.interval]
        now = int(utc_now().timestamp())
        start = int(spec.start.timestamp())
        stop = min(int(spec.end.timestamp()), now // step * step)
        if stop <= start:
            raise ValueError("No completed bars in requested window")
        with self.connection() as db:
            existing = {row[0] for row in db.execute(
                "SELECT opened FROM bars WHERE instrument=? AND interval=? AND opened>=? AND opened<?",
                (identity, spec.interval, start, stop))}
            row = db.execute("SELECT payload FROM instruments WHERE id=?", (identity,)).fetchone()
        instrument = Instrument.model_validate_json(row[0]) if row else await self.provider.instrument(spec.pair)
        # Group missing intervals so cache hits never redownload complete history.
        missing = [ts for ts in range(start, stop, step) if ts not in existing]
        ranges = []
        for ts in missing:
            if ranges and ranges[-1][1] == ts:
                ranges[-1][1] = ts + step
            else:
                ranges.append([ts, ts + step])
        if len(ranges) > 100:
            raise ValueError("Fragmented history requires smaller requests (maximum 100 gaps)")
        for left, right in ranges:
            candles = await self.provider.history(instrument, spec.interval,
                datetime.fromtimestamp(left, timezone.utc), datetime.fromtimestamp(right, timezone.utc))
            with self.connection() as db:
                db.execute("INSERT OR REPLACE INTO instruments VALUES (?,?)", (identity, instrument.model_dump_json()))
                db.executemany("INSERT OR IGNORE INTO bars VALUES (?,?,?,?)", [
                    (identity, spec.interval, int(bar.open_time.timestamp()), bar.model_dump_json()) for bar in candles])
        with self.connection() as db:
            rows = db.execute("SELECT opened,payload FROM bars WHERE instrument=? AND interval=? AND opened>=? AND opened<? ORDER BY opened",
                              (identity, spec.interval, start, stop)).fetchall()
            if not rows:
                raise ValueError("Provider returned no completed history; no market evidence available")
            present = {row[0] for row in rows}
            manifest = {"schema_version": 1, "specification": spec.model_dump(mode="json"),
                        "instrument": instrument.model_dump(mode="json"),
                        "bars": [json.loads(row[1]) for row in rows],
                        "missing_open_times": [datetime.fromtimestamp(ts, timezone.utc).isoformat()
                                               for ts in range(start, stop, step) if ts not in present],
                        "completed_end": datetime.fromtimestamp(stop, timezone.utc).isoformat()}
            payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False)
            fingerprint = hashlib.sha256(payload.encode()).hexdigest()
            db.execute("INSERT OR IGNORE INTO datasets VALUES (?,?)", (fingerprint, payload))
        return f"atlas-dataset:{fingerprint}"
