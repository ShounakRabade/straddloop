"""SQLite cache. One file holds every candle downloaded, a per-(series, day) fetch log that makes the
download resumable and gap-checkable, a per-day request counter and (optionally) the raw responses.

No credentials are ever written here.
"""
from __future__ import annotations

import sqlite3
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, underlying TEXT NOT NULL, segment TEXT NOT NULL,
  security_id TEXT NOT NULL, instrument TEXT NOT NULL, expiry_flag TEXT NOT NULL DEFAULT '',
  expiry_code INTEGER NOT NULL DEFAULT -1, label TEXT NOT NULL DEFAULT '', opt_type TEXT NOT NULL DEFAULT '',
  interval INTEGER NOT NULL,
  UNIQUE (kind, segment, security_id, instrument, expiry_flag, expiry_code, label, opt_type, interval));
CREATE TABLE IF NOT EXISTS fetch_log (
  series_id INTEGER NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL, bars INTEGER NOT NULL DEFAULT 0,
  fetched_at REAL NOT NULL, error TEXT, PRIMARY KEY (series_id, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS opt_candles (
  series_id INTEGER NOT NULL, ts INTEGER NOT NULL, open REAL, high REAL, low REAL, close REAL,
  volume REAL, oi REAL, iv REAL, strike REAL, spot REAL, PRIMARY KEY (series_id, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS idx_candles (
  series_id INTEGER NOT NULL, ts INTEGER NOT NULL, open REAL, high REAL, low REAL, close REAL,
  volume REAL, PRIMARY KEY (series_id, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS raw (
  id INTEGER PRIMARY KEY, series_id INTEGER, endpoint TEXT, request TEXT, fetched_at REAL, body BLOB);
CREATE TABLE IF NOT EXISTS request_count (day TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Series:
    kind: str            # 'opt' (rolling option) or 'idx' (underlying candles)
    underlying: str
    segment: str
    security_id: str
    instrument: str
    interval: int
    expiry_flag: str = ""
    expiry_code: int = -1
    label: str = ""      # ATM, ATM+1, ATM-2 ...
    opt_type: str = ""   # CE / PE

    def describe(self) -> str:
        if self.kind == "idx":
            return f"{self.underlying} daily" if self.interval == 0 else f"{self.underlying} index {self.interval}m"
        return f"{self.underlying} {self.expiry_flag} code{self.expiry_code} {self.label:>6s} {self.opt_type} {self.interval}m"


class Cache:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self._ids: dict[Series, int] = {}

    def close(self):
        self.db.close()

    def series_id(self, s: Series) -> int:
        if s in self._ids:
            return self._ids[s]
        key = (s.kind, s.segment, s.security_id, s.instrument, s.expiry_flag, s.expiry_code, s.label, s.opt_type, s.interval)
        row = self.db.execute("SELECT id FROM series WHERE kind=? AND segment=? AND security_id=? AND instrument=? AND "
                              "expiry_flag=? AND expiry_code=? AND label=? AND opt_type=? AND interval=?", key).fetchone()
        if row is None:
            cur = self.db.execute("INSERT INTO series (kind, underlying, segment, security_id, instrument, expiry_flag, "
                                  "expiry_code, label, opt_type, interval) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                  (s.kind, s.underlying, s.segment, s.security_id, s.instrument, s.expiry_flag,
                                   s.expiry_code, s.label, s.opt_type, s.interval))
            self.db.commit()
            sid = cur.lastrowid
        else:
            sid = row[0]
        self._ids[s] = sid
        return sid

    def all_series(self) -> list[tuple[int, Series]]:
        rows = self.db.execute("SELECT id, kind, underlying, segment, security_id, instrument, interval, expiry_flag, "
                               "expiry_code, label, opt_type FROM series").fetchall()
        return [(r[0], Series(*r[1:])) for r in rows]

    def fetch_status(self, sid: int) -> dict[str, tuple[str, int]]:
        return {d: (st, n) for d, st, n in self.db.execute(
            "SELECT day, status, bars FROM fetch_log WHERE series_id=?", (sid,))}

    def store_window(self, sid: int, kind: str, days: list[str], rows_by_day: dict[str, list[tuple]],
                     raw: tuple[str, str, bytes] | None = None):
        """Atomically store one API window: candles for every day it returned and a log row for every
        requested day ('ok' with bars, or 'empty')."""
        now = time.time()
        with self.db:
            table = "opt_candles" if kind == "opt" else "idx_candles"
            ncol = 11 if kind == "opt" else 7
            ph = ",".join("?" * ncol)
            for day in days:
                rows = rows_by_day.get(day, [])
                if rows:
                    self.db.executemany(f"INSERT OR REPLACE INTO {table} VALUES ({ph})", [(sid, *r) for r in rows])
                self.db.execute("INSERT OR REPLACE INTO fetch_log VALUES (?,?,?,?,?,NULL)",
                                (sid, day, "ok" if rows else "empty", len(rows), now))
            if raw is not None:
                endpoint, request, body = raw
                self.db.execute("INSERT INTO raw (series_id, endpoint, request, fetched_at, body) VALUES (?,?,?,?,?)",
                                (sid, endpoint, request, now, zlib.compress(body, 6)))

    def log_error(self, sid: int, days: list[str], error: str):
        now = time.time()
        with self.db:
            for day in days:
                self.db.execute("INSERT OR REPLACE INTO fetch_log VALUES (?,?,?,?,?,?)",
                                (sid, day, "error", 0, now, error[:300]))

    def bump_requests(self, day: str) -> int:
        with self.db:
            self.db.execute("INSERT INTO request_count VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET n = n + 1", (day,))
        return self.db.execute("SELECT n FROM request_count WHERE day=?", (day,)).fetchone()[0]

    def requests_on(self, day: str) -> int:
        r = self.db.execute("SELECT n FROM request_count WHERE day=?", (day,)).fetchone()
        return r[0] if r else 0

    def get_meta(self, key: str):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def set_meta(self, key: str, value: str):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))

    def opt_rows(self, sid: int, ts_from: int, ts_to: int):
        return self.db.execute("SELECT ts, open, high, low, close, volume, oi, iv, strike, spot FROM opt_candles "
                               "WHERE series_id=? AND ts>=? AND ts<? ORDER BY ts", (sid, ts_from, ts_to)).fetchall()

    def idx_rows(self, sid: int, ts_from: int, ts_to: int):
        return self.db.execute("SELECT ts, open, high, low, close, volume FROM idx_candles "
                               "WHERE series_id=? AND ts>=? AND ts<? ORDER BY ts", (sid, ts_from, ts_to)).fetchall()
