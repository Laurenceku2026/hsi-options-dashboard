"""Shared gate for Futu ``get_option_chain`` calls.

Futu OpenD allows at most 10 option-chain queries per 30 seconds for one
account, *across every connection*.  Four independent code paths used to call
it directly:

* the live dashboard (4 monthly boards per manual refresh),
* the 5-minute intraday capture (up to 13 monthly expiries),
* the 16:45 close-of-day chain snapshot (13 expiries),
* the 16:50 A/B/X tick snapshot (13 expiries).

The 5-minute timer issues its calls within ~3 seconds of each HH:00/HH:05
boundary, so a refresh clicked at the same moment used to be rejected with
"获取期权链频率太高，请求失败，每30秒最多10次".

This module puts every caller behind one cross-process sliding-window limiter
plus a short-TTL chain cache.  Membership of an option chain (code / strike /
expiry / C-P) changes only when HKEX lists new strikes, while prices and OI are
always fetched fresh via ``get_market_snapshot``.  Caching the *chain* therefore
does not make quotes stale.

SQLite + ``fcntl.flock`` are used instead of an in-process lock because the
Streamlit service and the systemd capture units are different processes.  On
platforms without ``fcntl`` (local Windows development) the protection falls
back to an in-process lock, which is enough for tests.
"""
from __future__ import annotations

import os
import pickle
import sqlite3
import threading
import time
import zlib
from contextlib import contextmanager
from typing import Any, Optional, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows dev boxes
    fcntl = None  # type: ignore[assignment]

# Keep two calls of headroom below Futu's hard 10/30s cap for consumers outside
# this project (e.g. a Futu terminal logged into the same account).
WINDOW = 30.0
MAX_CALLS = 8
TTL = 900.0
TTL_JITTER = 300.0
MAX_WAIT = 35.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chain_cache (
    key TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    payload BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS chain_calls (
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_chain_calls_ts ON chain_calls (ts);
"""

_LOCAL_LOCK = threading.RLock()


def cache_path() -> str:
    env = os.environ.get("HSI_CHAIN_CACHE_PATH")
    if env:
        return env
    # Same directory as the market database -> one shared file for the
    # Streamlit service and every systemd capture unit.
    from . import hkex_daily

    return str(hkex_daily.db_path().parent / "option_chain_cache.sqlite3")


def _connect() -> sqlite3.Connection:
    p = cache_path()
    parent = os.path.dirname(p)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(p, timeout=15)
    conn.executescript(_SCHEMA)
    return conn


@contextmanager
def _locked():
    """Serialize only the short DB bookkeeping, never the network call."""
    with _LOCAL_LOCK:
        if fcntl is None:
            yield
            return
        fh = open(cache_path() + ".lock", "a+")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
            fh.close()


def _ttl_for(key: str) -> float:
    # Deterministic per-key jitter so 13 expiries do not all expire at the
    # same 15-minute boundary and burst through the limiter together.
    return TTL + (zlib.crc32(key.encode("utf-8")) % int(TTL_JITTER))


def _ret_ok() -> Any:
    try:
        from futu import RET_OK

        return RET_OK
    except Exception:  # futu not installed (e.g. local unit tests)
        return 0


def _is_rate_limit(msg: Any) -> bool:
    s = str(msg)
    return "频率太高" in s or "频率过高" in s or "30秒最多" in s or "rate limit" in s.lower()


def _reserve(key: str, now: float) -> Tuple[bool, float, Optional[Any]]:
    """Under the global lock: return (reserved, wait_seconds, cached_frame)."""
    conn = _connect()
    try:
        row = conn.execute("SELECT ts, payload FROM chain_cache WHERE key=?", (key,)).fetchone()
        if row and now - float(row[0]) <= _ttl_for(key):
            return False, 0.0, pickle.loads(row[1])
        conn.execute("DELETE FROM chain_calls WHERE ts < ?", (now - WINDOW,))
        n = conn.execute("SELECT COUNT(*) FROM chain_calls WHERE ts >= ?", (now - WINDOW,)).fetchone()[0]
        if n < MAX_CALLS:
            conn.execute("INSERT INTO chain_calls (ts) VALUES (?)", (now,))
            conn.commit()
            return True, 0.0, None
        oldest = conn.execute(
            "SELECT MIN(ts) FROM chain_calls WHERE ts >= ?", (now - WINDOW,)
        ).fetchone()[0]
        conn.commit()
        wait = max(0.2, float(oldest or now) + WINDOW - now + 0.25)
        return False, wait, None
    finally:
        conn.close()


def _store(key: str, frame: Any) -> None:
    try:
        blob = sqlite3.Binary(pickle.dumps(frame, protocol=4))
    except Exception:
        return  # never let a cache write break a live quote
    with _locked():
        conn = _connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO chain_cache (key, ts, payload) VALUES (?,?,?)",
                (key, time.time(), blob),
            )
            conn.commit()
        finally:
            conn.close()


def get_option_chain(
    ctx,
    code: str,
    start: Optional[str] = None,
    end: Optional[str] = None,
    *,
    ttl: Optional[float] = None,
    max_wait: float = MAX_WAIT,
):
    """Drop-in replacement for ``ctx.get_option_chain`` -> ``(ret, data)``.

    Successful chains are cached for ~15 minutes; real calls are paced by a
    global 8-per-30s sliding window.  A rate-limit rejection from an outside
    consumer is retried once inside the same ``max_wait`` budget.
    """
    key = f"{code}|{start}|{end}"
    deadline = time.time() + max_wait
    attempts = 0
    while attempts < 2:
        attempts += 1
        while True:
            now = time.time()
            with _locked():
                reserved, wait, cached = _reserve(key, now)
            if cached is not None:
                return _ret_ok(), cached
            if reserved:
                break
            if now + wait > deadline:
                return -1, "獲取期權鏈頻率過高：已達共享限速上限，請稍後再刷新"
            time.sleep(min(wait, max(0.05, deadline - now)))
        try:
            ret, data = ctx.get_option_chain(code, start=start, end=end)
        except Exception as exc:  # OpenD may be down mid-refresh
            return -1, str(exc)
        if ret == _ret_ok() and data is not None and not getattr(data, "empty", False):
            _store(key, data)
            return ret, data
        if _is_rate_limit(data) and time.time() < deadline:
            # An external consumer used the remaining headroom. Wait for the
            # window to roll over, then re-enter the reservation loop.
            time.sleep(min(WINDOW + 0.5, max(0.05, deadline - time.time())))
            continue
        return ret, data
    return -1, "獲取期權鏈頻率過高：請稍後再刷新"


def stats() -> dict:
    """Small diagnostic for ops checks (no secrets, no chain contents)."""
    with _locked():
        conn = _connect()
        try:
            now = time.time()
            calls = conn.execute(
                "SELECT COUNT(*) FROM chain_calls WHERE ts >= ?", (now - WINDOW,)
            ).fetchone()[0]
            rows = conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM chain_cache").fetchone()
            return {
                "path": cache_path(),
                "calls_in_window": calls,
                "max_calls": MAX_CALLS,
                "window": WINDOW,
                "cached_chains": rows[0],
                "oldest_cache_ts": rows[1],
                "newest_cache_ts": rows[2],
            }
        finally:
            conn.close()
