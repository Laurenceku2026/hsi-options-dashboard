"""Shared, single-writer "live board" snapshot for the dashboard front end.

Multi-user plan, steps 0 + 1
----------------------------
Before this module, every Streamlit session called ``load_dashboard_data`` on
first visit and on every manual refresh: N users meant N OpenD quote contexts,
N sets of option-chain / market-snapshot / ticker calls, N computations of
OIC / walls / resonance and N copies of the resulting DataFrames in memory.
The Futu account quota (and the 1.7 GiB ECS) were shared by all of them.

Now:

* one systemd capture unit (``hsi-live-board.timer``) runs the fetch AND the
  computation, then writes the *finished* ``DashboardData`` into a single row
  of ``live_board.sqlite3``;
* every Streamlit session reads that row.  Reading one compressed blob is
  cheap, so the number of users barely affects the ECS or the Futu quota;
* a cross-process single-flight lock covers the fallback direct fetch (used
  only when the capture unit has not produced a fresh snapshot yet), so N
  simultaneous first visits can never open N quote contexts.  The capture
  unit takes the same lock, so the foreground fallback and the background
  writer are mutually exclusive too.

The module deliberately avoids Streamlit / futu imports: the systemd unit is
a plain Python process and unit tests run without Streamlit installed.
"""
from __future__ import annotations

import os
import pickle
import sqlite3
import threading
import time
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows dev boxes
    fcntl = None  # type: ignore[assignment]

# The timer writes every 60s; allow two missed runs before calling the shared
# layer stale and falling back to a direct (single-flight protected) fetch.
SNAPSHOT_TTL = float(os.environ.get("HSI_LIVE_BOARD_TTL", "180"))
# Minimum spacing between fallback direct fetches, across ALL processes.
MIN_DIRECT_INTERVAL = float(os.environ.get("HSI_LIVE_BOARD_MIN_DIRECT", "30"))
LOCK_WAIT = float(os.environ.get("HSI_LIVE_BOARD_LOCK_WAIT", "25"))
LOG_KEEP = 300

_LOCAL_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_board (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    ts          REAL NOT NULL,
    fetched_at  TEXT NOT NULL,
    endpoint    TEXT NOT NULL,
    status      TEXT NOT NULL,
    payload     BLOB
);
CREATE TABLE IF NOT EXISTS live_board_log (
    ts     REAL NOT NULL,
    status TEXT NOT NULL,
    note   TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_live_board_log_ts ON live_board_log (ts);
"""


def db_path() -> Path:
    env = os.environ.get("HSI_LIVE_BOARD_DB")
    if env:
        return Path(env)
    from . import hkex_daily

    return hkex_daily.db_path().parent / "live_board.sqlite3"


def lock_path() -> Path:
    return Path(str(db_path()) + ".lock")


def connect() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=15)
    conn.executescript(_SCHEMA)
    return conn


def log_run(status: str, note: str = "") -> None:
    """Append a small diagnostic row and keep the log bounded."""
    try:
        conn = connect()
        try:
            now = time.time()
            conn.execute(
                "INSERT INTO live_board_log (ts, status, note) VALUES (?,?,?)",
                (now, status, str(note)[:300]),
            )
            conn.execute(
                "DELETE FROM live_board_log WHERE ts < ?", (now - 7 * 86400,)
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # diagnostics must never break a capture or a page load


def write_snapshot(data: Any, status: Optional[str] = None) -> None:
    """Publish one finished ``DashboardData`` as THE shared live board."""
    state = status or ("error" if getattr(data, "err", None) else "ok")
    try:
        blob = sqlite3.Binary(zlib.compress(pickle.dumps(data, protocol=4), 6))
    except Exception as exc:  # pragma: no cover - defensive
        log_run("serialize_error", str(exc))
        return
    conn = connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO live_board "
            "(id, ts, fetched_at, endpoint, status, payload) VALUES (1,?,?,?,?,?)",
            (
                time.time(),
                str(getattr(data, "fetched_at", "") or ""),
                str(getattr(data, "endpoint", "") or ""),
                state,
                blob,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    log_run("write_" + state, f"fetched_at={getattr(data, 'fetched_at', '')}")


def touch_snapshot(max_age: Optional[float] = None) -> bool:
    """Re-stamp an existing healthy snapshot without touching OpenD.

    Off-session / 5-minute-boundary runs use this so the front end keeps
    reading the last good board instead of falling back to a direct fetch.
    ``fetched_at`` stays unchanged: it is the time the data was captured.
    """
    limit = SNAPSHOT_TTL * 4 if max_age is None else max_age
    try:
        conn = connect()
        try:
            row = conn.execute(
                "SELECT ts, status, payload FROM live_board WHERE id = 1"
            ).fetchone()
            if row is None or row[1] != "ok" or row[2] is None:
                return False
            if limit > 0 and time.time() - float(row[0]) > limit:
                return False
            conn.execute("UPDATE live_board SET ts = ? WHERE id = 1", (time.time(),))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        return False
    log_run("touch", "off-session keep-alive")
    return True


def read_snapshot(max_age: Optional[float] = None) -> Optional[Any]:
    """Return the shared ``DashboardData`` when a fresh, healthy one exists."""
    limit = SNAPSHOT_TTL if max_age is None else max_age
    try:
        conn = connect()
        try:
            row = conn.execute(
                "SELECT ts, status, payload FROM live_board WHERE id = 1"
            ).fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    if row is None:
        return None
    ts, status, payload = float(row[0]), row[1], row[2]
    if status != "ok" or payload is None:
        return None
    if limit > 0 and time.time() - ts > limit:
        return None
    try:
        return pickle.loads(zlib.decompress(bytes(payload)))
    except Exception:
        log_run("deserialize_error")
        return None


def snapshot_meta() -> Dict[str, Any]:
    """Small ops-friendly status (no chain contents, no secrets)."""
    try:
        conn = connect()
        try:
            row = conn.execute(
                "SELECT ts, fetched_at, endpoint, status, payload "
                "FROM live_board WHERE id = 1"
            ).fetchone()
        finally:
            conn.close()
    except Exception as exc:
        return {"available": False, "error": str(exc)}
    if row is None:
        return {"available": False}
    ts = float(row[0])
    return {
        "available": True,
        "age": round(time.time() - ts, 1),
        "fetched_at": row[1],
        "endpoint": row[2],
        "status": row[3],
        "bytes": len(row[4]) if row[4] is not None else 0,
        "db": str(db_path()),
    }


def last_direct_fetch() -> float:
    try:
        conn = connect()
        try:
            row = conn.execute(
                "SELECT MAX(ts) FROM live_board_log WHERE status = 'direct'"
            ).fetchone()
        finally:
            conn.close()
        return float(row[0]) if row and row[0] is not None else 0.0
    except Exception:
        return 0.0


def can_direct_fetch() -> bool:
    """Global (cross-process) minimum interval for fallback direct fetches."""
    return time.time() - last_direct_fetch() >= MIN_DIRECT_INTERVAL


def mark_direct_fetch() -> None:
    log_run("direct", "fallback fetch started")


@contextmanager
def single_flight(wait: Optional[float] = None) -> Iterator[bool]:
    """Hold an exclusive cross-process lock for the WHOLE fallback fetch.

    Yields True when the lock was acquired within ``wait`` seconds, False
    otherwise (the caller should then re-read the snapshot the winner wrote).
    On Windows (no fcntl) it falls back to an in-process lock, which is enough
    for local unit tests.
    """
    budget = LOCK_WAIT if wait is None else wait
    deadline = time.time() + budget
    if fcntl is None:  # pragma: no cover - Windows dev boxes
        got = _LOCAL_LOCK.acquire(timeout=max(0.0, budget))
        try:
            yield got
        finally:
            if got:
                _LOCAL_LOCK.release()
        return
    lock_path().parent.mkdir(parents=True, exist_ok=True)
    fh = open(str(lock_path()), "a+")
    got = False
    try:
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.time() >= deadline:
                    break
                time.sleep(0.15)
        yield got
    finally:
        if got:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()
