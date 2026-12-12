"""Versioned evidence ledger with durable outbox dispatch to LOCAL-LITE."""
import asyncio
import hashlib
import json
from importlib.metadata import version
import platform
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from datetime import timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from project_invest.domain.clock import utc_now
from project_invest.domain.models import ResearchJob, ResearchJobStatus
from project_invest.services.research_methods import METHOD_VERSION, cross_report, strategy_report


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def utc():
    return utc_now().isoformat()


def code_fingerprint():
    return hashlib.sha256(b"".join((Path(__file__).parent / name).read_bytes().replace(b"\r\n", b"\n")
        for name in ("experiments.py", "research_methods.py", "market_time.py", "../domain/instruments.py"))).hexdigest()


class ExperimentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    hypothesis: str = Field(min_length=5, max_length=500)
    kind: Literal["buy_hold", "trend", "volatility", "cross_market"]
    datasets: dict[str, str]
    start: AwareDatetime
    train_end: AwareDatetime
    validation_end: AwareDatetime
    end: AwareDatetime
    seed: int = Field(default=42, ge=0, le=2**32-1)
    lookback: int = Field(default=20, ge=5, le=120)
    target_vol: float = Field(default=.01, gt=0, le=.1)
    event_quantile: float = Field(default=.8, ge=.5, le=.95)
    fee_bps: float = Field(default=3, ge=0, le=100)
    slippage_bps: float = Field(default=8, ge=0, le=100)

    @model_validator(mode="after")
    def windows(self):
        for name in ("start", "train_end", "validation_end", "end"):
            setattr(self, name, getattr(self, name).astimezone(timezone.utc))
        if not self.start < self.train_end < self.validation_end < self.end:
            raise ValueError("Strictly ordered train/validation/test boundaries required")
        if self.end - self.start > timedelta(days=366):
            raise ValueError("LOCAL-LITE experiments are bounded to 366 days")
        if set(self.datasets) != ({"equity", "btc", "eth"} if self.kind == "cross_market" else {"asset"}):
            raise ValueError("Dataset roles must match the experiment type")
        if any(len(key) != 64 or any(c not in '0123456789abcdef' for c in key) for key in self.datasets.values()):
            raise ValueError("Dataset references must be SHA-256 fingerprints")
        return self


class ExperimentCancelled(Exception):
    pass


class ExperimentEngine:
    def __init__(self, root, atlas, jobs):
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.path, self.atlas, self.jobs = root / "evidence.sqlite3", atlas, jobs
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 1:
                raise ValueError("Unsupported future evidence schema")
            # Migration 0 -> 1 is additive, atomic, and does not alter Atlas/legacy tables.
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS experiments (id TEXT PRIMARY KEY, spec TEXT NOT NULL, created TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, experiment TEXT NOT NULL,
                status TEXT NOT NULL, payload TEXT NOT NULL, result TEXT, checksum TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS attempt_experiment ON attempts(experiment)")
            db.execute("CREATE INDEX IF NOT EXISTS attempt_active ON attempts(status) WHERE status IN ('queued', 'running')")
            db.execute("PRAGMA user_version=1")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def submit(self, spec: ExperimentSpec, reproduce=False, *, source_attempt_id: str | None = None):
        for fingerprint in spec.datasets.values():
            if self.atlas.dataset(fingerprint) is None:
                raise ValueError("Dataset not found: " + fingerprint)
        code_hash = code_fingerprint()
        saved = {"specification": spec.model_dump(mode="json"), "method_version": METHOD_VERSION, "code_fingerprint": code_hash}
        identity = digest(saved)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO experiments VALUES (?,?,?)", (identity, canonical(saved), utc()))
            if source_attempt_id is None:
                existing = db.execute("SELECT id FROM attempts WHERE experiment=? ORDER BY rowid DESC LIMIT 1", (identity,)).fetchone()
            else:
                existing = db.execute("SELECT id FROM attempts WHERE id=? AND experiment=?",
                                      (source_attempt_id, identity)).fetchone()
                if existing is None:
                    raise ValueError("Selected attempt does not match the experiment specification and code")
            if existing and not reproduce and source_attempt_id is None:
                attempt_id = existing["id"]
            else:
                attempt_id = uuid4().hex
                payload = {"attempt_id": attempt_id, "experiment_id": identity, "created_at": utc(), "started_at": None,
                           "completed_at": None, "progress": 0, "failure_reason": None,
                           "ledger_specification_count_at_submission": db.execute("SELECT COUNT(*) FROM experiments").fetchone()[0],
                           "reproduces_attempt": existing["id"] if existing else None}
                db.execute("INSERT INTO attempts VALUES (?,?,?,?,NULL,NULL)", (attempt_id, identity, "queued", canonical(payload)))
        self.dispatch(attempt_id)
        return self.get(attempt_id)

    def reproduce(self, attempt_id):
        record = self.get(attempt_id)
        if record["code_fingerprint"] != code_fingerprint():
            raise ValueError("Research code changed; restore the recorded revision/code before exact reproduction, or submit a new experiment")
        return self.submit(ExperimentSpec.model_validate(record["specification"]), source_attempt_id=attempt_id)

    def dispatch(self, attempt_id):
        record = self.get(attempt_id)
        if record["status"] == "queued" and self.jobs.get_job(attempt_id) is None:
            try:
                self.jobs.create_job(ResearchJob(job_id=attempt_id, job_type="experiment", purpose=record["specification"]["hypothesis"][:240],
                    experiment_config={"attempt_id": attempt_id}))
            except Exception:
                if self.jobs.get_job(attempt_id) is None:
                    raise

    def recover(self):
        with self.connection() as db:
            active = db.execute("SELECT id, status FROM attempts WHERE status IN ('queued', 'running') ORDER BY rowid").fetchall()
        for attempt_id, status in active:
            if status == "running":
                self.finish(attempt_id, "failed", failure="Interrupted experiment; manual reproduction required")
            else:
                job = self.jobs.get_job(attempt_id)
                if job and job.status in {ResearchJobStatus.FAILED, ResearchJobStatus.CANCELLED}:
                    self.finish(attempt_id, job.status.value, failure=job.failure_reason or "Cancelled before execution")
                else:
                    self.dispatch(attempt_id)

    def get(self, attempt_id):
        with self.connection() as db:
            row = db.execute("SELECT a.*, e.spec FROM attempts a JOIN experiments e ON a.experiment=e.id WHERE a.id=?", (attempt_id,)).fetchone()
        if row is None:
            raise KeyError(attempt_id)
        return self._record(row)

    @staticmethod
    def _record(row):
        record = {**json.loads(row["payload"]), **json.loads(row["spec"]), "status": row["status"],
                  "result_checksum": row["checksum"]}
        if "result" in row.keys():
            record["result"] = json.loads(row["result"]) if row["result"] else None
        return record

    def list(self, limit=100, *, include_result=True):
        columns = "a.payload, e.spec, a.status, a.checksum"
        if include_result:
            columns += ", a.result"
        with self.connection() as db:
            rows = db.execute(f"SELECT {columns} FROM attempts a JOIN experiments e ON a.experiment=e.id "
                              "ORDER BY a.rowid DESC LIMIT ?", (limit,))
            return [self._record(row) for row in rows]

    def update(self, attempt_id, status=None, **fields):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload,status FROM attempts WHERE id=?", (attempt_id,)).fetchone()
            payload = {**json.loads(row[0]), **fields}
            db.execute("UPDATE attempts SET status=?,payload=? WHERE id=?", (status or row[1], canonical(payload), attempt_id))

    def finish(self, attempt_id, status, result=None, failure=None):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM attempts WHERE id=?", (attempt_id,)).fetchone()
            payload = {**json.loads(row[0]), "completed_at": utc(), "failure_reason": failure, "progress": 1 if result else 0}
            db.execute("UPDATE attempts SET status=?,payload=?,result=?,checksum=? WHERE id=?",
                (status, canonical(payload), canonical(result) if result else None, digest(result) if result else None, attempt_id))

    async def run(self, attempt_id):
        record = self.get(attempt_id)
        if record["status"] != "queued":
            raise ValueError("Experiment attempt is not queued")
        try:
            revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=3).stdout.strip() or "unavailable"
        except (OSError, subprocess.TimeoutExpired):
            revision = "unavailable"
        self.update(attempt_id, "running", started_at=utc(), git_revision=revision,
                    environment={"python": platform.python_version(), "platform": platform.platform(),
                                 "dependencies": {name: version(name) for name in ("pydantic", "httpx")}}, progress=.05)
        begun, cpu_begun, checkpoints = time.perf_counter(), time.process_time(), 0
        async def checkpoint():
            nonlocal checkpoints
            await asyncio.sleep(0)
            job = self.jobs.get_job(attempt_id)
            if job and job.cancellation_requested_at:
                raise ExperimentCancelled("Cancelled by user")
            checkpoints += 1
            if checkpoints % 10 == 0:
                self.update(attempt_id, progress=min(.95, .1 + checkpoints / 500))
        try:
            await checkpoint()
            if record["code_fingerprint"] != code_fingerprint():
                raise ValueError("Research code changed since submission")
            spec = ExperimentSpec.model_validate(record["specification"])
            datasets = {role: self.atlas.dataset(key) for role, key in spec.datasets.items()}
            for role, data in datasets.items():
                if data is None or digest(data) != spec.datasets[role]:
                    raise ValueError("Dataset checksum mismatch or missing snapshot")
                if data["instrument"]["provider"] not in {"yahoo", "binance_public_spot"} or data.get("synthetic", False):
                    raise ValueError("Synthetic or unsupported provenance is not historical research evidence")
                if len(data["bars"]) > 10000:
                    raise ValueError("Dataset exceeds LOCAL-LITE 10,000-bar limit")
            if spec.kind == "cross_market":
                for role, suffix in (("btc", "BTC/USDT"), ("eth", "ETH/USDT")):
                    instrument = datasets[role]["instrument"]
                    if (instrument["instrument_id"] != "BINANCE:SPOT:" + suffix
                            or instrument.get("asset_class") != "crypto_spot"
                            or instrument.get("provider") != "binance_public_spot"):
                        raise ValueError("Cross-market roles must use Binance BTC/USDT and ETH/USDT")
                equity = datasets["equity"]["instrument"]
                if (equity.get("asset_class") != "equity" or equity.get("provider") != "yahoo"
                        or not equity["instrument_id"].startswith("NSE:EQUITY:")
                        or datasets["equity"]["specification"]["interval"] != "1d"):
                    raise ValueError("Cross-market equity role requires an NSE daily equity dataset")
                if datasets["equity"].get("calendar_version") != "NSE-CM-2025-v1":
                    raise ValueError("Verified equity calendar snapshot required")
                result = await cross_report(spec, datasets, checkpoint)
            else:
                result = await strategy_report(spec, datasets["asset"], checkpoint)
            await checkpoint()
            result.update({"hypothesis": spec.hypothesis, "dataset_fingerprints": spec.datasets,
                           "instruments": {role: data["instrument"] for role, data in datasets.items()},
                           "data_coverage": {role: {"bars": len(data["bars"]), "first": data["bars"][0]["open_time"] if data["bars"] else None,
                               "last": data["bars"][-1]["available_at"] if data["bars"] else None} for role, data in datasets.items()},
                           "availability_assumptions": "Yahoo daily close +15 minutes; Binance close +60 seconds for cross features; historical publication not verified",
                           "specification": spec.model_dump(mode="json")})
            if record.get("reproduces_attempt"):
                original = self.get(record["reproduces_attempt"])
                self.update(attempt_id, reproduced_checksum_match=(digest(result) == original["result_checksum"]) if original["result_checksum"] else None)
            self.finish(attempt_id, "succeeded", result=result)
        except ExperimentCancelled as exc:
            self.finish(attempt_id, "cancelled", failure=str(exc))
        except asyncio.CancelledError:
            self.finish(attempt_id, "failed", failure="Execution interrupted or timed out; manually reproduce")
            raise
        except Exception as exc:
            self.finish(attempt_id, "failed", failure=str(exc)[:500])
            raise
        finally:
            try:
                import psutil
                rss = psutil.Process().memory_info().rss
            except (ImportError, OSError):
                rss = None
            self.update(attempt_id, runtime_seconds=time.perf_counter()-begun, cpu_seconds=time.process_time()-cpu_begun,
                        process_rss_bytes_at_completion=rss)
        return "experiment-attempt:" + attempt_id
