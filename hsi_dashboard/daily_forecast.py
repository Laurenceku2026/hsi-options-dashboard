"""Deterministic daily forecast + prediction log for the HSI options board.

The friend's hand-drawn daily path is replaced by a transparent, versioned
model: it only uses data available BEFORE day ``d`` (T+1 discipline, same rule
as ``sim_engine``), then writes ``predicted high / low / close / direction``
into ``daily_forecast_log``. After the close, ``settle`` fills in the actuals
and hit flags so "70% correct daily" and "daily range matches" become
measurable. LLM insight is deliberately NOT used to produce numbers: it only
writes narrative text elsewhere in the app.

Actual index high/low/close are proxied by the 5-minute spot samples in
``futu_intraday_snapshot``; ``settle`` also accepts explicit overrides for a
later day-K reconciliation.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from statistics import median
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from . import hkex_daily

MODEL_V1 = "v1-range-flow"
RANGE_SOURCES = ("v1", "oi_ab")


def range_source() -> str:
    """Production band source.  Default stays v1 until a research arm clears
    the walk-forward sample threshold; ``HSI_DAILY_RANGE_SOURCE=oi_ab`` opts in."""
    v = str(os.environ.get("HSI_DAILY_RANGE_SOURCE", "v1")).strip().lower()
    return v if v in RANGE_SOURCES else "v1"


def _apply_oi_range(conn, d: str, p: Dict[str, Any], f: Dict[str, Any]) -> Dict[str, Any]:
    """Overlay the versioned OI x A/B/X research band when explicitly opted in."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_oi_range'"
    ).fetchone()
    if not exists:
        return p
    cur = conn.execute(
        "SELECT range_low, range_high, centre, model FROM research_oi_range "
        "WHERE d=? ORDER BY captured_at DESC LIMIT 1", (d,)
    )
    row = cur.fetchone()
    if not row or row[0] is None or row[1] is None or row[1] <= row[0]:
        return p
    out = dict(p)
    out["pred_low"] = float(row[0])
    out["pred_high"] = float(row[1])
    if row[2]:
        out["pred_close"] = float(row[2])
    f = dict(f)
    f["range_source"] = "oi_ab"
    f["oi_range_model"] = row[3]
    out["features"] = f
    return out
_DIR_EPS = 0.08          # |bias| below this is a flat call
_DRIFT_K = 0.25           # fraction of the daily range used as directional drift
_COVER_HIT = 0.80         # range hit threshold on overlap coverage

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_forecast_log (
    d TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    anchor REAL, pred_high REAL, pred_low REAL, pred_close REAL,
    pred_dir TEXT, bias REAL, range_pct REAL,
    features TEXT NOT NULL DEFAULT '{}',
    actual_high REAL, actual_low REAL, actual_close REAL,
    dir_hit INTEGER, range_hit INTEGER, range_cover REAL, close_err REAL,
    captured_at TEXT NOT NULL,
    settled_at TEXT
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_forecast_settled
    ON daily_forecast_log (settled_at, d);
CREATE INDEX IF NOT EXISTS ix_intraday_day_ts
    ON futu_intraday_snapshot (d, ts);
"""


def connect():
    # The forecast indexes reference the intraday snapshot tables, so make
    # sure those base tables exist before creating indexes on them.
    from . import flow_snapshot
    conn = hkex_daily.connect()
    conn.executescript(flow_snapshot.SCHEMA)
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def _rows(conn, sql: str, args=()) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def realized_daily(conn, limit: int = 120) -> List[Dict[str, Any]]:
    """Per-day spot high / low / close from the 5-minute snapshot table."""
    sql = """
        SELECT s.d AS d, MIN(s.spot) AS lo, MAX(s.spot) AS hi, COUNT(*) AS bars,
               (SELECT s2.spot FROM futu_intraday_snapshot s2
                 WHERE s2.d = s.d
                   AND s2.ts = (SELECT MAX(s3.ts) FROM futu_intraday_snapshot s3
                                WHERE s3.d = s.d)
                 LIMIT 1) AS close
        FROM futu_intraday_snapshot s
        WHERE s.spot > 0
        GROUP BY s.d
        ORDER BY s.d DESC
        LIMIT ?
    """
    rows = _rows(conn, sql, (int(limit),))
    return list(reversed(rows))


def flow_daily(conn, d: str) -> Dict[str, float]:
    sql = """
        SELECT COALESCE(SUM(a_turnover), 0) a, COALESCE(SUM(b_turnover), 0) b,
               COALESCE(SUM(x_turnover), 0) x, COALESCE(SUM(tick_sample), 0) ticks,
               COUNT(*) n
        FROM abx_daily_snapshot WHERE d = ?
    """
    return _rows(conn, sql, (d,))[0]


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def build_features(conn, d: str) -> Dict[str, Any]:
    """Only strictly-prior days are used; no look-ahead into ``d``."""
    hist = [r for r in realized_daily(conn) if r["d"] < d]
    last = hist[-1] if hist else None
    if not last or not last.get("close"):
        return {}
    ranges = [
        (r["hi"] - r["lo"]) / r["close"]
        for r in hist[-10:]
        if r.get("close") and r.get("hi") and r.get("lo")
    ]
    realized = float(median(ranges)) if ranges else 0.012
    realized = _clip(realized, 0.004, 0.06)

    flow_days = _rows(
        conn,
        "SELECT d FROM abx_daily_snapshot WHERE d < ? GROUP BY d ORDER BY d DESC LIMIT 1",
        (d,),
    )
    flow = flow_daily(conn, flow_days[0]["d"]) if flow_days else {"a": 0.0, "b": 0.0, "x": 0.0}
    total = float(flow["a"]) + float(flow["b"]) + float(flow["x"])
    bias = _clip((float(flow["a"]) - float(flow["b"])) / total, -1.0, 1.0) if total > 0 else 0.0

    return {
        "anchor_day": last["d"],
        "last_close": float(last["close"]),
        "realized_range_pct": realized,
        "flow_day": flow_days[0]["d"] if flow_days else "",
        "flow_a": float(flow["a"]), "flow_b": float(flow["b"]), "flow_x": float(flow["x"]),
        "bias": bias,
        "history_days": len(hist),
    }


def forecast_from_features(f: Dict[str, Any]) -> Dict[str, Any]:
    """Pure arithmetic so the model can be unit-tested without SQLite."""
    if not f:
        return {}
    last_close = float(f["last_close"])
    realized = float(f["realized_range_pct"])
    bias = float(f["bias"])
    range_pct = _clip(realized * (1.0 + 0.3 * abs(bias)), 0.004, 0.08)
    anchor = last_close * (1.0 + _DRIFT_K * bias * range_pct)
    half = range_pct * last_close / 2.0
    direction = "up" if bias > _DIR_EPS else ("down" if bias < -_DIR_EPS else "flat")
    return {
        "model": MODEL_V1,
        "anchor": last_close,
        "pred_high": anchor + half,
        "pred_low": anchor - half,
        "pred_close": anchor,
        "pred_dir": direction,
        "bias": bias,
        "range_pct": range_pct,
    }


def _published(conn, d: str, status: str) -> Dict[str, Any]:
    """Return the stored pre-open band without recomputing it."""
    row = _rows(conn, "SELECT * FROM daily_forecast_log WHERE d=?", (d,))[0]
    return {
        "d": d, "status": status,
        "model": row["model"], "anchor": row["anchor"],
        "pred_high": row["pred_high"], "pred_low": row["pred_low"],
        "pred_close": row["pred_close"], "pred_dir": row["pred_dir"],
        "bias": row["bias"], "range_pct": row["range_pct"],
        "captured_at": row["captured_at"],
    }


def predict(conn, d: str, *, force: bool = False) -> Dict[str, Any]:
    """Publish the pre-open forecast for day ``d`` ONCE, then lock the band.

    The daily range is meant to be fixed before the open; re-running the timer
    or refreshing the page must not let intraday data revise it.  A deliberate
    recompute is still possible with ``force=True`` (CLI ``--force``), which
    keeps the same row and never touches ``actual_*`` / ``settled_at``.
    """
    if not force:
        existing = _rows(conn, "SELECT 1 FROM daily_forecast_log WHERE d=?", (d,))
        if existing:
            return _published(conn, d, "locked")
    f = build_features(conn, d)
    if not f:
        return {"d": d, "status": "no_history"}
    p = forecast_from_features(f)
    if range_source() == "oi_ab":
        p = _apply_oi_range(conn, d, p, f)
    feats = p.pop("features", f)
    conflict = """
        ON CONFLICT(d) DO UPDATE SET
            model=excluded.model, anchor=excluded.anchor,
            pred_high=excluded.pred_high, pred_low=excluded.pred_low,
            pred_close=excluded.pred_close, pred_dir=excluded.pred_dir,
            bias=excluded.bias, range_pct=excluded.range_pct,
            features=excluded.features, captured_at=excluded.captured_at
    """ if force else "ON CONFLICT(d) DO NOTHING"
    cur = conn.execute(
        """
        INSERT INTO daily_forecast_log
            (d, model, anchor, pred_high, pred_low, pred_close, pred_dir,
             bias, range_pct, features, captured_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """ + conflict,
        (d, p["model"], p["anchor"], p["pred_high"], p["pred_low"], p["pred_close"],
         p["pred_dir"], p["bias"], p["range_pct"],
         json.dumps(feats, ensure_ascii=False), _now()),
    )
    conn.commit()
    return _published(conn, d, "ok" if cur.rowcount > 0 else "locked")


def settle(conn, d: str, *, actual_high: Optional[float] = None,
           actual_low: Optional[float] = None,
           actual_close: Optional[float] = None) -> Dict[str, Any]:
    """Fill actuals and hit flags. Explicit values override snapshot proxies."""
    row = _rows(conn, "SELECT * FROM daily_forecast_log WHERE d = ?", (d,))
    if not row:
        return {"d": d, "status": "no_forecast"}
    fc = row[0]
    real = [r for r in realized_daily(conn) if r["d"] == d]
    if not real and actual_close is None:
        return {"d": d, "status": "no_actual"}
    r = real[0] if real else {}
    hi = float(actual_high if actual_high is not None else (r.get("hi") or 0))
    lo = float(actual_low if actual_low is not None else (r.get("lo") or 0))
    close = float(actual_close if actual_close is not None else (r.get("close") or 0))
    if min(hi, lo, close) <= 0:
        return {"d": d, "status": "no_actual"}

    anchor = float(fc["anchor"])
    eps = 0.15 * float(fc["range_pct"]) * anchor
    actual_dir = "up" if close - anchor > eps else ("down" if close - anchor < -eps else "flat")
    dir_hit = 1 if fc["pred_dir"] == actual_dir else 0

    p_lo, p_hi = float(fc["pred_low"]), float(fc["pred_high"])
    overlap = max(0.0, min(hi, p_hi) - max(lo, p_lo))
    span = max(hi - lo, 1e-9)
    cover = _clip(overlap / span, 0.0, 1.0)
    close_err = (close - float(fc["pred_close"])) / anchor

    conn.execute(
        """
        UPDATE daily_forecast_log SET actual_high=?, actual_low=?, actual_close=?,
            dir_hit=?, range_hit=?, range_cover=?, close_err=?, settled_at=?
        WHERE d=?
        """,
        (hi, lo, close, dir_hit, 1 if cover >= _COVER_HIT else 0, cover, close_err, _now(), d),
    )
    conn.commit()
    return {"d": d, "status": "ok", "dir_hit": dir_hit, "range_cover": cover,
            "close_err": close_err, "actual_close": close}


def evaluate(conn, days: int = 60) -> Dict[str, Any]:
    rows = _rows(conn, "SELECT * FROM daily_forecast_log WHERE settled_at IS NOT NULL ORDER BY d DESC LIMIT ?",
                 (int(days),))
    out: Dict[str, Any] = {
        "samples": len(rows), "dir_hit_rate": None, "range_hit_rate": None,
        "avg_range_cover": None, "mae_close": None, "model": MODEL_V1,
    }
    if rows:
        out["dir_hit_rate"] = sum(r["dir_hit"] for r in rows) / len(rows)
        out["range_hit_rate"] = sum(r["range_hit"] for r in rows) / len(rows)
        out["avg_range_cover"] = sum(r["range_cover"] for r in rows) / len(rows)
        out["mae_close"] = sum(abs(r["close_err"]) for r in rows) / len(rows)
    return out


def frame(conn, limit: int = 60):
    import pandas as pd
    rows = _rows(conn, "SELECT * FROM daily_forecast_log ORDER BY d DESC LIMIT ?", (int(limit),))
    return pd.DataFrame(list(reversed(rows)))


def is_trading_day(conn, d: str) -> bool:
    """HKEX daily-report calendar; unknown days keep the legacy behaviour."""
    try:
        r = conn.execute("SELECT is_trading FROM trading_calendar WHERE d=?", (str(d),)).fetchone()
    except Exception:  # noqa: BLE001 - calendar table may not exist yet
        return True
    if r is None:
        # Calendar only contains days with an ingested HKEX final report.  For
        # not-yet-ingested days, weekdays are the conservative default (public
        # holidays are corrected once the report arrives).
        from datetime import date as _date
        s = str(d)
        try:
            return _date(int(s[:4]), int(s[4:6]), int(s[6:8])).weekday() < 5
        except (ValueError, IndexError):
            return True
    return bool(r[0])


def pending_settlements(conn, limit: int = 10) -> List[str]:
    return [r["d"] for r in _rows(
        conn,
        "SELECT d FROM daily_forecast_log WHERE settled_at IS NULL AND d < ? ORDER BY d LIMIT ?",
        (datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d"), int(limit)),
    )]
