"""
book_match/cache.py — on-disk key/value cache with TTL, backed by sqlite.

Same pattern as concert_radar/cache.py (kept independent here since
book_match must work whether or not the concert-radar branch is merged).
Used by google_books.py so re-runs don't re-hit the API for the same
titles, and survive a Railway restart (st.session_state does not).
"""

import json
import os
import sqlite3
import time
import threading

import storage

_LOCK = threading.Lock()
_DB_PATH = os.path.join(storage.data_dir(), "cache_books.sqlite")


def _ensure_db():
    os.makedirs(os.path.dirname(_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(_DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS kv ("
        " key TEXT PRIMARY KEY,"
        " value TEXT NOT NULL,"
        " expires_at REAL NOT NULL"
        ")"
    )
    conn.commit()
    return conn


def get(key):
    with _LOCK:
        conn = _ensure_db()
        try:
            row = conn.execute(
                "SELECT value, expires_at FROM kv WHERE key = ?", (key,)
            ).fetchone()
        finally:
            conn.close()
    if not row:
        return None
    value, expires_at = row
    if expires_at < time.time():
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def set(key, value, ttl_seconds):
    with _LOCK:
        conn = _ensure_db()
        try:
            conn.execute(
                "INSERT INTO kv (key, value, expires_at) VALUES (?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                " expires_at=excluded.expires_at",
                (key, json.dumps(value), time.time() + ttl_seconds),
            )
            conn.commit()
        finally:
            conn.close()


def cached(key, ttl_seconds, fetch_fn):
    hit = get(key)
    if hit is not None:
        return hit
    value = fetch_fn()
    if value is not None:
        set(key, value, ttl_seconds)
    return value


TTL_BOOK_SEARCH = 30 * 24 * 3600   # book metadata is effectively static
