"""Private single-operator notebook with bounded, parameterized retrieval."""
from contextlib import closing, contextmanager
import json
import math
import re
import shutil
import sqlite3
import time

from .inference import MIB, Unavailable


class Notebook:
    def __init__(self, root, policy):
        self.root, self.policy = root, policy

    @contextmanager
    def connect(self):
        if self.policy.quota_mib < 16:
            raise Unavailable("Set a confirmed notebook storage budget of at least 16 MiB.")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if shutil.disk_usage(self.root).free < 16*MIB:
            raise Unavailable("Insufficient notebook storage.")
        with closing(sqlite3.connect(self.root / "intelligence.sqlite", timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete = ON")
            pages = self.policy.quota_mib * MIB // (2 * db.execute("PRAGMA page_size").fetchone()[0])
            db.execute(f"PRAGMA max_page_count = {pages}")
            db.execute("""CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER, symbol TEXT, kind TEXT,
                source TEXT, body TEXT, model TEXT, vector TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviews (
                symbol TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, reviewed_at INTEGER NOT NULL)""")
            db.execute("DELETE FROM notes WHERE created <= ?", (time.time()-86400*self.policy.retention_days,))
            db.execute("DELETE FROM reviews WHERE reviewed_at <= ?", (time.time()-86400*self.policy.retention_days,))
            yield db

    def reviewed_at(self, symbol, fingerprint):
        with self.connect() as db:
            row = db.execute("SELECT reviewed_at FROM reviews WHERE symbol=? AND fingerprint=?",
                             (symbol, fingerprint)).fetchone()
            return row[0] if row else None

    def prior_sources(self, symbol, current):
        """Read references only. Neither model prose nor manual notes enter unattended reviews."""
        with self.connect() as db:
            return [row[0] for row in db.execute(
                """SELECT source FROM notes WHERE kind='automatic' AND symbol=? AND source<>?
                   GROUP BY source ORDER BY max(id) DESC LIMIT 3""", (symbol, current))]

    def record_review(self, symbol, fingerprint, source, body, model):
        # connect() acquires the SQLite write transaction during retention cleanup.
        # Keep the cursor even if an operator subsequently deletes the note.
        with self.connect() as db:
            if db.execute("SELECT 1 FROM reviews WHERE symbol=? AND fingerprint=?",
                          (symbol, fingerprint)).fetchone():
                return False
            db.execute("""DELETE FROM notes WHERE id IN (
                SELECT id FROM notes WHERE symbol=? AND kind='automatic'
                ORDER BY id DESC LIMIT -1 OFFSET 11)""", (symbol,))
            if len(body) > 6000 or db.execute("SELECT count(*) FROM notes").fetchone()[0] >= 500:
                raise Unavailable("Review exceeds notebook capacity.")
            now = int(time.time())
            db.execute("INSERT INTO notes VALUES(NULL,?,?, 'automatic',?,?,?,NULL)",
                       (now, symbol, source, body, model))
            db.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?)", (symbol, fingerprint, now))
            return now

    def save(self, symbol, kind, source, body, model=None, vector=None):
        with self.connect() as db:
            if db.execute("SELECT count(*) FROM notes").fetchone()[0] >= 500:
                raise Unavailable("Notebook full. Export and remove old records.")
            return db.execute("INSERT INTO notes VALUES(NULL,?,?,?,?,?,?,?)",
                    (int(time.time()), symbol, kind, source, body[:6000], model,
                     json.dumps(vector) if vector else None)).lastrowid

    def export(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT id,created,symbol,kind,source,body,model FROM notes ORDER BY id DESC")]

    def remove(self, note_id):
        with self.connect() as db:
            return db.execute("DELETE FROM notes WHERE id=?", (note_id,)).rowcount

    def recall(self, symbol, question, model=None, vector=None):
        words = set(re.findall(r"\w{3,}", question.lower()))
        with self.connect() as db:
            rows = db.execute("SELECT * FROM notes WHERE symbol=? ORDER BY id DESC LIMIT 50", (symbol,))
            ranked = []
            for row in rows:
                score = len(words.intersection(re.findall(r"\w{3,}", row["body"].lower())))
                if vector and row["model"] == model and row["vector"]:
                    old = json.loads(row["vector"])
                    if len(old) == len(vector):
                        norm = math.hypot(*old) * math.hypot(*vector)
                        if norm:
                            score += sum(a*b for a, b in zip(old, vector)) / norm
                if score > 0 or row["kind"] == "preference":
                    ranked.append((score, row["id"], row["body"][:300]))
        return {f"note-{i}": body for _, i, body in sorted(ranked, reverse=True)[:3]}
