"""Tiny SQLite store for jobs and clips."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  title TEXT DEFAULT '',
  uploader TEXT DEFAULT '',
  campaign TEXT DEFAULT '',
  status TEXT DEFAULT 'queued',   -- queued | running | done | error
  stage TEXT DEFAULT '',
  error TEXT DEFAULT '',
  options TEXT DEFAULT '{}',
  created REAL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS found (
  video_id TEXT PRIMARY KEY,
  url TEXT, title TEXT, channel TEXT, channel_url TEXT,
  views INTEGER DEFAULT 0, duration REAL DEFAULT 0, uploaded REAL DEFAULT 0,
  score REAL DEFAULT 0, source TEXT DEFAULT '',
  status TEXT DEFAULT '',          -- queued | skipped
  reason TEXT DEFAULT '',
  job_id INTEGER,
  found_at REAL
);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  start REAL, end REAL, score REAL,
  hook TEXT DEFAULT '',
  transcript TEXT DEFAULT '',
  path TEXT DEFAULT '',
  status TEXT DEFAULT 'new',      -- new | approved | rejected
  created REAL
);
"""


def init(data_dir: Path) -> None:
    global _conn
    data_dir.mkdir(parents=True, exist_ok=True)
    _conn = sqlite3.connect(data_dir / "klipin.db", check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.executescript(SCHEMA)
    from .campaigns import SCHEMA as CAMPAIGNS
    _conn.executescript(CAMPAIGNS)
    _conn.executescript("""CREATE TABLE IF NOT EXISTS viral (
      video_id TEXT, profile TEXT, url TEXT, title TEXT, channel TEXT, views INTEGER DEFAULT 0,
      duration REAL DEFAULT 0, uploaded REAL DEFAULT 0, per_day REAL DEFAULT 0, tags TEXT DEFAULT '',
      found_at REAL, PRIMARY KEY (video_id, profile))""")
    have = {r[1] for r in _conn.execute("PRAGMA table_info(clips)")}
    for col, typ in (("src_path", "TEXT DEFAULT ''"), ("src_offset", "REAL DEFAULT 0"),
                     ("posted", "TEXT DEFAULT ''"), ("title", "TEXT DEFAULT ''"),
                     ("peak", "REAL DEFAULT -1")):
        if col not in have:
            _conn.execute(f"ALTER TABLE clips ADD COLUMN {col} {typ}")
    have = {r[1] for r in _conn.execute("PRAGMA table_info(jobs)")}
    for col, typ in (("duration", "REAL DEFAULT 0"), ("mode", "TEXT DEFAULT ''"),
                     ("campaign_id", "INTEGER DEFAULT 0")):
        if col not in have:
            _conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
    # jobs that were running when the app stopped go back to the queue
    _conn.execute("UPDATE jobs SET status='queued' WHERE status='running'")
    _conn.commit()


def q(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        cur = _conn.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        _conn.commit()
        return rows


def ex(sql: str, args: tuple = ()) -> int:
    with _lock:
        cur = _conn.execute(sql, args)
        _conn.commit()
        return cur.lastrowid


def add_job(source: str, options: dict | None = None) -> int:
    return ex("INSERT INTO jobs (source, options, created) VALUES (?,?,?)",
              (source, json.dumps(options or {}), time.time()))


def update_job(job_id: int, **fields) -> None:
    keys = ", ".join(f"{k}=?" for k in fields)
    ex(f"UPDATE jobs SET {keys} WHERE id=?", (*fields.values(), job_id))


def get_job(job_id: int) -> dict | None:
    rows = q("SELECT * FROM jobs WHERE id=?", (job_id,))
    return rows[0] if rows else None


def add_clip(job_id: int, **fields) -> int:
    fields["job_id"] = job_id
    fields["created"] = time.time()
    keys = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    return ex(f"INSERT INTO clips ({keys}) VALUES ({marks})", tuple(fields.values()))


def update_clip(clip_id: int, **fields) -> None:
    keys = ", ".join(f"{k}=?" for k in fields)
    ex(f"UPDATE clips SET {keys} WHERE id=?", (*fields.values(), clip_id))


def get_clip(clip_id: int) -> dict | None:
    rows = q("SELECT * FROM clips WHERE id=?", (clip_id,))
    return rows[0] if rows else None


def get_setting(key: str, default=None):
    rows = q("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(rows[0]["value"]) if rows else default


def set_setting(key: str, value) -> None:
    ex("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
       (key, json.dumps(value)))
