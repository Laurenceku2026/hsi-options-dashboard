"""Research-only shadow of the daily forecast (v2 night-anchor candidate).

IMPORTANT: this module NEVER writes to ``daily_forecast_log``,
``futu_night_snapshot`` or any table the live dashboard reads.  It lives in
separate ``research_*`` / ``daily_forecast_shadow`` tables so the production
v1 pipeline and every number shown in the app stay byte-for-byte unchanged.

Purpose: turn the "wait for enough samples" period into an evidence period.
Two arms are written for each trading day and settled identically:

* ``v1``  - exact reproduction of ``daily_forecast.forecast_from_features``
            (same features, same arithmetic, just replayed on backfilled bars)
* ``v2``  - anchor starts from the 22:30 night session instead of the T-1
            day-session close; the interval also absorbs the overnight gap and
            the night-session amplitude instead of being clipped to 0.4%

T+1 discipline: ``build_features`` only reads days strictly before ``d`` plus
the night session that BELONGS TO ``d`` (22:25 HKT on the prior evening to
03:05 HKT, which is fully known by the 09:15 pre-open forecast).  Backfilled
bars are historical facts, not look-ahead.

The ``HK.HSImain`` continuous main-contract series is spliced across monthly
rollovers; features therefore record ``night_bars`` / ``night_change_pts`` so a
rollover jump can be flagged during evaluation.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from . import daily_forecast, flow_snapshot, hkex_daily

MODEL_V2 = "v2-night-anchor"
ARMS = ("v1", "v2")
SPOT_CODE = "HK.800000"
_NIGHT_CODE = flow_snapshot.NIGHT_FUTURES_CODE
_DIR_EPS = 0.08
_DRIFT_K = 0.25
_COVER_HIT = 0.80

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_bar_5m (
    ts TEXT NOT NULL,
    code TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL,
    volume REAL, turnover REAL,
    filled_at TEXT NOT NULL,
    PRIMARY KEY (ts, code)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_research_bar_code_ts
    ON research_bar_5m (code, ts);
CREATE TABLE IF NOT EXISTS research_fill_log (
    code TEXT NOT NULL, start_d TEXT NOT NULL, end_d TEXT NOT NULL,
    rows INTEGER NOT NULL, status TEXT NOT NULL, note TEXT DEFAULT '',
    filled_at TEXT NOT NULL,
    PRIMARY KEY (code, start_d, end_d)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily_forecast_shadow (
    d TEXT NOT NULL, arm TEXT NOT NULL,
    model TEXT NOT NULL,
    anchor REAL, pred_high REAL, pred_low REAL, pred_close REAL,
    pred_dir TEXT, bias REAL, range_pct REAL,
    features TEXT NOT NULL DEFAULT '{}',
    actual_high REAL, actual_low REAL, actual_close REAL,
    dir_hit INTEGER, range_hit INTEGER, range_cover REAL, close_err REAL,
    captured_at TEXT NOT NULL, settled_at TEXT,
    PRIMARY KEY (d, arm)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_shadow_settled
    ON daily_forecast_shadow (settled_at, arm, d);
"""


def connect() -> sqlite3.Connection:
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def _rows(conn, sql: str, args=()) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _dt(ts: str) -> datetime:
    """'YYYYMMDDHHMM' -> HKT datetime."""
    s = str(ts)
    return datetime(int(s[:4]), int(s[4:6]), int(s[6:8]),
                    int(s[8:10]), int(s[10:12]), tzinfo=ZoneInfo("Asia/Hong_Kong"))


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


# ---------------------------------------------------------------------------
# Backfilled bar access
# ---------------------------------------------------------------------------
def bars(conn, code: str) -> List[Dict[str, Any]]:
    return _rows(conn, "SELECT * FROM research_bar_5m WHERE code=? ORDER BY ts", (code,))


def spot_days(conn) -> List[Dict[str, Any]]:
    """Per-day high / low / close from backfilled 5-minute spot K-line bars."""
    rows = _rows(
        conn,
        "SELECT substr(ts,1,8) d, MAX(high) hi, MIN(low) lo, COUNT(*) n "
        "FROM research_bar_5m WHERE code=? AND close>0 GROUP BY substr(ts,1,8) ORDER BY d",
        (SPOT_CODE,),
    )
    out: List[Dict[str, Any]] = []
    for r in rows:
        last = conn.execute(
            "SELECT close FROM research_bar_5m WHERE code=? AND ts LIKE ? ORDER BY ts DESC LIMIT 1",
            (SPOT_CODE, str(r["d"]) + "%"),
        ).fetchone()
        out.append({"d": str(r["d"]), "hi": float(r["hi"] or 0),
                    "lo": float(r["lo"] or 0), "close": float(last[0] or 0) if last else 0.0,
                    "bars": int(r["n"])})
    return [r for r in out if r["close"] > 0 and r["hi"] >= r["lo"]]


def _empty_night() -> Dict[str, Any]:
    return {"bars": 0, "first": 0.0, "last": 0.0, "hi": 0.0, "lo": 0.0,
            "first_ts": "", "last_ts": "", "change_pts": 0.0, "source": "none"}


def _add_night(out: Dict[str, Any], r: Dict[str, Any]) -> None:
    c = float(r["close"] or 0)
    if c <= 0:
        return
    if not out["bars"]:
        out.update(first=c, hi=float(r["high"] or c), lo=float(r["low"] or c),
                   first_ts=str(r["ts"]))
    out["bars"] += 1
    out["last"] = c
    out["hi"] = max(out["hi"], float(r["high"] or c))
    out["lo"] = min(out["lo"], float(r["low"] or c))
    out["last_ts"] = str(r["ts"])
    out["change_pts"] = out["last"] - out["first"]


def night_index(conn) -> Dict[str, Dict[str, Any]]:
    """One-pass index: trading day -> aggregated night session (for backtests)."""
    rows = _rows(
        conn,
        "SELECT ts, high, low, close FROM research_bar_5m WHERE code=? ORDER BY ts",
        (_NIGHT_CODE,),
    )
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        dt = _dt(r["ts"])
        if not flow_snapshot.in_night_session(dt):
            continue
        d = flow_snapshot.night_session_day(dt)
        _add_night(out.setdefault(d, _empty_night()), r)
    return out


def snapshot_night_for_day(conn, d: str) -> Dict[str, Any]:
    """Overnight data captured BEFORE the open by the night-futures timer.

    ``futu_night_snapshot`` stores the T+1 futures last price every 5 minutes
    (22:30-03:00 HKT), fully known by the 09:15 pre-open forecast.  It is used
    as a fallback only for days with no backfilled 5-minute K-line bars, so the
    historical backtest (which passes ``night_idx``) keeps its original basis.
    The futures price is a proxy for the spot overnight gap and carries basis.
    """
    out = _empty_night()
    try:
        rows = _rows(
            conn,
            "SELECT ts, last FROM futu_night_snapshot WHERE d=? AND last>0 ORDER BY ts",
            (str(d),),
        )
    except Exception:  # noqa: BLE001 - table may not exist on a fresh box
        return out
    for r in rows:
        v = float(r["last"] or 0)
        if v <= 0:
            continue
        if not out["bars"]:
            out.update(first=v, hi=v, lo=v, first_ts=str(r["ts"]))
        out["bars"] += 1
        out["last"] = v
        out["hi"] = max(out["hi"], v)
        out["lo"] = min(out["lo"], v)
        out["last_ts"] = str(r["ts"])
        out["change_pts"] = out["last"] - out["first"]
    if out["bars"]:
        out["source"] = "night_snapshot"
    return out


def night_for_day(conn, d: str, index: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Night-futures bars belonging to trading day ``d`` (22:25 -> 03:05)."""
    if index is not None:
        return index.get(str(d), _empty_night())
    out = _empty_night()
    rows = _rows(
        conn,
        "SELECT ts, high, low, close FROM research_bar_5m WHERE code=? ORDER BY ts",
        (_NIGHT_CODE,),
    )
    for r in rows:
        dt = _dt(r["ts"])
        if flow_snapshot.in_night_session(dt) and flow_snapshot.night_session_day(dt) == str(d):
            _add_night(out, r)
    if out["bars"]:
        out["source"] = "research_bar"
        return out
    return snapshot_night_for_day(conn, d)


# ---------------------------------------------------------------------------
# Features / forecast (pure arithmetic, no Futu dependency)
# ---------------------------------------------------------------------------
def build_features(conn, d: str, night_idx: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Strictly-prior days + the night session belonging to ``d``. No look-ahead."""
    hist = [r for r in spot_days(conn) if r["d"] < str(d)]
    last = hist[-1] if hist else None
    if not last or not last.get("close"):
        return {}
    ranges = [
        (r["hi"] - r["lo"]) / r["close"]
        for r in hist[-10:]
        if r.get("close") and r.get("hi") and r.get("lo")
    ]
    realized = _clip(float(median(ranges)) if ranges else 0.012, 0.004, 0.06)

    flow_days = _rows(
        conn,
        "SELECT d FROM abx_daily_snapshot WHERE d < ? GROUP BY d ORDER BY d DESC LIMIT 1",
        (str(d),),
    )
    flow = daily_forecast.flow_daily(conn, flow_days[0]["d"]) if flow_days else {
        "a": 0.0, "b": 0.0, "x": 0.0}
    total = float(flow["a"]) + float(flow["b"]) + float(flow["x"])
    bias = _clip((float(flow["a"]) - float(flow["b"])) / total, -1.0, 1.0) if total > 0 else 0.0

    night = night_for_day(conn, d, night_idx)
    gap_pts = night["last"] - last["close"] if night["bars"] else 0.0
    gap_pct = gap_pts / last["close"] if last["close"] else 0.0
    amp_pct = (night["hi"] - night["lo"]) / last["close"] if night["bars"] and last["close"] else 0.0

    return {
        "anchor_day": last["d"],
        "last_close": float(last["close"]),
        "realized_range_pct": realized,
        "flow_day": flow_days[0]["d"] if flow_days else "",
        "flow_a": float(flow["a"]), "flow_b": float(flow["b"]), "flow_x": float(flow["x"]),
        "bias": bias,
        "bias_source": "abx_tick" if flow_days else "none",
        "history_days": len(hist),
        "night_bars": night["bars"],
        "night_source": night.get("source", "none"),
        "night_first": night["first"],
        "night_last": night["last"],
        "night_first_ts": night["first_ts"],
        "night_last_ts": night["last_ts"],
        "night_change_pts": night["change_pts"],
        "night_amp_pct": amp_pct,
        "gap_pts": gap_pts,
        "gap_pct": gap_pct,
    }


def forecast_from_features(f: Dict[str, Any], arm: str) -> Dict[str, Any]:
    """``v1`` is delegated to production code verbatim; ``v2`` is the candidate."""
    if not f:
        return {}
    if arm == "v1":
        return daily_forecast.forecast_from_features(f)
    last_close = float(f["last_close"])
    realized = float(f["realized_range_pct"])
    bias = float(f["bias"])
    gap = float(f.get("gap_pct", 0.0))
    amp = float(f.get("night_amp_pct", 0.0))
    # The 22:30-anchored interval must cover the overnight gap and the night
    # amplitude; v1's 0.4% floor is what made today's open fall outside the band.
    range_pct = _clip(realized * (1.0 + 0.3 * abs(bias)) + 0.5 * amp + 0.5 * abs(gap),
                      0.004, 0.12)
    anchor_spot = last_close * (1.0 + gap)
    center = anchor_spot * (1.0 + _DRIFT_K * bias * range_pct)
    half = range_pct * anchor_spot / 2.0
    direction = "up" if bias > _DIR_EPS else ("down" if bias < -_DIR_EPS else "flat")
    return {
        "model": MODEL_V2,
        "anchor": anchor_spot,
        "pred_high": center + half,
        "pred_low": center - half,
        "pred_close": center,
        "pred_dir": direction,
        "bias": bias,
        "range_pct": range_pct,
    }


# ---------------------------------------------------------------------------
# Shadow log
# ---------------------------------------------------------------------------
def predict(conn, d: str, night_idx: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    f = build_features(conn, d, night_idx)
    if not f:
        return {"d": d, "status": "no_history"}
    out = {}
    for arm in ARMS:
        p = forecast_from_features(f, arm)
        conn.execute(
            """
            INSERT INTO daily_forecast_shadow
                (d, arm, model, anchor, pred_high, pred_low, pred_close, pred_dir,
                 bias, range_pct, features, captured_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(d, arm) DO UPDATE SET
                model=excluded.model, anchor=excluded.anchor,
                pred_high=excluded.pred_high, pred_low=excluded.pred_low,
                pred_close=excluded.pred_close, pred_dir=excluded.pred_dir,
                bias=excluded.bias, range_pct=excluded.range_pct,
                features=excluded.features, captured_at=excluded.captured_at
            """,
            (str(d), arm, p["model"], p["anchor"], p["pred_high"], p["pred_low"],
             p["pred_close"], p["pred_dir"], p["bias"], p["range_pct"],
             json.dumps(f, ensure_ascii=False), _now()),
        )
        out[arm] = p
    conn.commit()
    return {"d": str(d), "status": "ok", **out}


def settle(conn, d: str) -> Dict[str, Any]:
    real = [r for r in spot_days(conn) if r["d"] == str(d)]
    if not real:
        return {"d": str(d), "status": "no_actual"}
    r = real[0]
    hi, lo, close = float(r["hi"]), float(r["lo"]), float(r["close"])
    if min(hi, lo, close) <= 0:
        return {"d": str(d), "status": "no_actual"}
    out = {}
    rows = _rows(conn, "SELECT * FROM daily_forecast_shadow WHERE d=?", (str(d),))
    for fc in rows:
        anchor = float(fc["anchor"])
        eps = 0.15 * float(fc["range_pct"]) * anchor
        actual_dir = "up" if close - anchor > eps else ("down" if close - anchor < -eps else "flat")
        dir_hit = 1 if fc["pred_dir"] == actual_dir else 0
        p_lo, p_hi = float(fc["pred_low"]), float(fc["pred_high"])
        overlap = max(0.0, min(hi, p_hi) - max(lo, p_lo))
        cover = _clip(overlap / max(hi - lo, 1e-9), 0.0, 1.0)
        close_err = (close - float(fc["pred_close"])) / anchor
        conn.execute(
            """UPDATE daily_forecast_shadow SET actual_high=?, actual_low=?, actual_close=?,
                   dir_hit=?, range_hit=?, range_cover=?, close_err=?, settled_at=?
               WHERE d=? AND arm=?""",
            (hi, lo, close, dir_hit, 1 if cover >= _COVER_HIT else 0, cover,
             close_err, _now(), str(d), fc["arm"]),
        )
        out[fc["arm"]] = {"dir_hit": dir_hit, "range_cover": cover, "close_err": close_err}
    conn.commit()
    return {"d": str(d), "status": "ok", **out}


def evaluate(conn, days: int = 120) -> Dict[str, Any]:
    out: Dict[str, Any] = {"arms": {}, "min_samples": 20}
    for arm in ARMS:
        rows = _rows(
            conn,
            "SELECT * FROM daily_forecast_shadow WHERE arm=? AND settled_at IS NOT NULL "
            "ORDER BY d DESC LIMIT ?",
            (arm, int(days)),
        )
        n = len(rows)
        rec: Dict[str, Any] = {"samples": n, "dir_hit_rate": None, "range_hit_rate": None,
                               "avg_range_cover": None, "mae_close": None,
                               "enough": n >= 20}
        if rows:
            rec["dir_hit_rate"] = sum(r["dir_hit"] for r in rows) / n
            rec["range_hit_rate"] = sum(r["range_hit"] for r in rows) / n
            rec["avg_range_cover"] = sum(r["range_cover"] for r in rows) / n
            rec["mae_close"] = sum(abs(r["close_err"]) for r in rows) / n
        out["arms"][arm] = rec
    return out


def backtest(conn, days: int = 120) -> Dict[str, Any]:
    """Replay shadow predict+settle over backfilled trading days (research only)."""
    days_list = [r["d"] for r in spot_days(conn)][-int(days):]
    done = 0
    idx = night_index(conn)
    for d in days_list:
        if predict(conn, d, idx).get("status") == "ok":
            settle(conn, d)
            done += 1
    return {"days": len(days_list), "replayed": done, **evaluate(conn, days)}
