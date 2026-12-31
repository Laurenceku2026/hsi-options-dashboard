"""Monthly / quarterly / yearly rolling forecasts with a real track record.

The friend makes MONTH-ahead path calls (e.g. "26 Dec -> 230" computed a month
ago).  This module adds the same horizons to the app, but in a way that can be
audited:

* TARGET = HKEX HSI option expiry (the second last trading day of the contract
  month).  Month = this month, quarter = next 3/6/9/12 month, year = December.
* DAILY REVISION = every trading day the pre-open timer writes one immutable
  vintage row keyed by (as_of, horizon, target_d).  Re-running the same day
  updates that row; past vintages are NEVER rewritten.
* TRACK RECORD = after the target day passes, the settle timer fills the actual
  close, |error| and band hit on EVERY vintage, so "did revisions converge?"
  is measurable instead of anecdotal.

Method is deliberately transparent statistics, not an LLM or a hidden rule:
centre = latest close x (1 + drift x days_left); half-band = z x daily_vol x
sqrt(days_left) x base (random-walk scaling).  drift/vol come from the last 20
settled daily closes.  No claim of accuracy is made - the point is to START
recording a track record today.
"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import daily_forecast, hkex_daily

HORIZONS = ("month", "quarter", "year")
MODEL = "hz-stat-vol"
_Z = 1.0                  # ~68% band under a normal random walk
_DRIFT_CLIP = 0.002       # cap daily drift at 0.2%
_VOL_RANGE = (0.004, 0.04)
_DEFAULT_VOL = 0.012
_LOOKBACK = 20
_MIN_SAMPLES = 10        # below this: no fitted drift, use the conservative vol
_MAX_DRIFT_DAYS = 20     # directional drift is only extrapolated ~1 month

SCHEMA = """
CREATE TABLE IF NOT EXISTS horizon_forecast (
    as_of TEXT NOT NULL,
    horizon TEXT NOT NULL,
    target_d TEXT NOT NULL,
    base REAL, pred_low REAL, pred_high REAL, pred_close REAL, pred_dir TEXT,
    drift REAL, vol REAL, days_left INTEGER, sample_days INTEGER,
    method TEXT NOT NULL DEFAULT 'stat-vol',
    features TEXT NOT NULL DEFAULT '{}',
    actual_close REAL, err_pct REAL, hit INTEGER, settled_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (as_of, horizon, target_d)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_hz_target ON horizon_forecast (horizon, target_d);
CREATE INDEX IF NOT EXISTS ix_hz_settled ON horizon_forecast (settled_at, horizon);
"""


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def _rows(conn, sql: str, args=()) -> List[Dict[str, Any]]:
    return [dict(r) if not isinstance(r, dict) else r
            for r in conn.execute(sql, args).fetchall()]


def _date(d: str) -> date:
    s = str(d)
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


# ---------------------------------------------------------------------------
# HKEX expiry / calendar helpers (pure where possible)
# ---------------------------------------------------------------------------
def _candidate_months(as_of: str, horizon: str) -> List[Tuple[int, int]]:
    d = _date(as_of)
    out: List[Tuple[int, int]] = []
    if horizon == "month":
        for k in range(6):
            m, y = d.month + k, d.year
            while m > 12:
                m -= 12
                y += 1
            out.append((y, m))
    elif horizon == "quarter":
        q = [3, 6, 9, 12]
        # A full quarter ahead, not the current quarter's last few days.
        start = d + timedelta(days=80)
        y, m = start.year, start.month
        m = next((x for x in q if x >= m), q[0])
        if m < start.month:
            y += 1
        for _ in range(6):
            out.append((y, m))
            m += 3
            if m > 12:
                m -= 12
                y += 1
    else:  # year -> December roughly 12 months out
        start = d + timedelta(days=350)
        for k in range(3):
            out.append((start.year + k, 12))
    return out


def _month_workdays(y: int, m: int) -> List[str]:
    cur = date(y, m, 1)
    out: List[str] = []
    while cur.month == m:
        if cur.weekday() < 5:
            out.append(cur.strftime("%Y%m%d"))
        cur += timedelta(days=1)
    return out


def expiry_day(conn, as_of: str, horizon: str) -> Dict[str, Any]:
    """Second last trading day of the contract month (HKEX HSI option expiry)."""
    for y, m in _candidate_months(as_of, horizon):
        prefix = f"{y:04d}{m:02d}"
        try:
            cal = [str(r[0]) for r in conn.execute(
                "SELECT d FROM trading_calendar WHERE is_trading=1 AND d LIKE ? ORDER BY d",
                (prefix + "%",)).fetchall()]
        except Exception:  # noqa: BLE001
            cal = []
        wd = _month_workdays(y, m)
        # The HKEX calendar only contains days whose final report has already
        # been ingested.  A partial current month must NOT be treated as a
        # complete month (its "second last" would be a stale mid-month day).
        complete = bool(cal) and bool(wd) and cal[-1] >= wd[-1]
        if complete and len(cal) >= 2:
            target, source = cal[-2], "hkex_calendar"
        else:
            if len(wd) < 2:
                continue
            target, source = wd[-2], "weekday_estimate"
        if target >= str(as_of):
            return {"target_d": target, "expiry_source": source,
                    "contract_month": prefix}
    # Defensive: ~63 trading days ahead, never a look-ahead into the past.
    d = _date(as_of) + timedelta(days=91)
    return {"target_d": d.strftime("%Y%m%d"), "expiry_source": "fallback",
            "contract_month": d.strftime("%Y%m")}


def trading_days_left(conn, as_of: str, target_d: str) -> int:
    try:
        n = conn.execute(
            "SELECT COUNT(*) FROM trading_calendar WHERE is_trading=1 AND d>? AND d<=?",
            (str(as_of), str(target_d))).fetchone()[0]
        if n:
            return int(n)
    except Exception:  # noqa: BLE001
        pass
    a, b = _date(as_of), _date(target_d)
    days, cur = 0, a + timedelta(days=1)
    while cur <= b:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


# ---------------------------------------------------------------------------
# Estimation / forecast (pure arithmetic)
# ---------------------------------------------------------------------------
def estimate(closes: List[float], lookback: int = _LOOKBACK) -> Dict[str, float]:
    """Drift + daily volatility from settled closes; clipped, never fitted."""
    vals = [float(v) for v in closes if float(v or 0) > 0][-(int(lookback) + 1):]
    rets = [vals[i] / vals[i - 1] - 1.0 for i in range(1, len(vals))]
    n = len(rets)
    if n < _MIN_SAMPLES:
        # Too few settled closes to fit anything: no directional claim, just a
        # conservative volatility band.  This is stated in the UI caption.
        return {"drift": 0.0, "vol": _DEFAULT_VOL, "sample_days": n,
                "estimated": False}
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / (n - 1)
    return {"drift": _clip(mean, -_DRIFT_CLIP, _DRIFT_CLIP),
            "vol": _clip(math.sqrt(var), *_VOL_RANGE),
            "sample_days": n, "estimated": True}


def values(base: float, drift: float, vol: float, days_left: int) -> Dict[str, Any]:
    """Random-walk scaling: drift grows with t, band with sqrt(t)."""
    d = max(0, int(days_left))
    base = float(base)
    drift_days = min(d, _MAX_DRIFT_DAYS)
    center = base * (1.0 + float(drift) * drift_days)
    half = _Z * float(vol) * math.sqrt(d) * base
    sig = float(vol) * math.sqrt(d)
    bias = (float(drift) * drift_days / sig) if sig > 0 else 0.0
    direction = "up" if bias > 0.25 else ("down" if bias < -0.25 else "flat")
    return {"base": base, "pred_low": center - half, "pred_high": center + half,
            "pred_close": center, "pred_dir": direction,
            "drift": float(drift), "vol": float(vol), "days_left": d}


def settled_closes(conn, as_of: str) -> List[float]:
    out: List[float] = []
    try:
        for r in conn.execute(
            "SELECT actual_close FROM daily_forecast_log WHERE settled_at IS NOT NULL "
            "AND d<=? AND actual_close>0 ORDER BY d", (str(as_of),)).fetchall():
            out.append(float(r[0]))
    except Exception:  # noqa: BLE001
        pass
    if not out:
        try:
            out = [float(r["close"]) for r in daily_forecast.realized_daily(conn, 120)
                   if r["d"] <= str(as_of) and r.get("close")]
        except Exception:  # noqa: BLE001
            pass
    return out


def update(conn, as_of: str) -> Dict[str, Any]:
    """Publish ONE revised vintage per horizon for ``as_of`` (idempotent)."""
    if not daily_forecast.is_trading_day(conn, as_of):
        return {"as_of": str(as_of), "status": "non_trading_day"}
    closes = settled_closes(conn, as_of)
    base = closes[-1] if closes else 0.0
    est = estimate(closes)
    out: Dict[str, Any] = {"as_of": str(as_of), "base": base, "horizons": {}}
    if base <= 0:
        return {"as_of": str(as_of), "status": "no_close"}
    for h in HORIZONS:
        exp = expiry_day(conn, as_of, h)
        target = exp["target_d"]
        days = trading_days_left(conn, as_of, target)
        p = values(base, est["drift"], est["vol"], days)
        feats = {"expiry_source": exp["expiry_source"],
                 "contract_month": exp["contract_month"],
                 "sample_days": est["sample_days"], "base_source": "settled_close"}
        conn.execute(
            """
            INSERT INTO horizon_forecast
                (as_of, horizon, target_d, base, pred_low, pred_high, pred_close,
                 pred_dir, drift, vol, days_left, sample_days, method, features, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(as_of, horizon, target_d) DO UPDATE SET
                base=excluded.base, pred_low=excluded.pred_low,
                pred_high=excluded.pred_high, pred_close=excluded.pred_close,
                pred_dir=excluded.pred_dir, drift=excluded.drift, vol=excluded.vol,
                days_left=excluded.days_left, sample_days=excluded.sample_days,
                features=excluded.features, created_at=excluded.created_at
            """,
            (str(as_of), h, target, p["base"], p["pred_low"], p["pred_high"],
             p["pred_close"], p["pred_dir"], p["drift"], p["vol"], d_days(p["days_left"]),
             est["sample_days"], MODEL, json.dumps(feats, ensure_ascii=False), _now()),
        )
        out["horizons"][h] = {**p, "target_d": target, **feats}
    conn.commit()
    return out


def d_days(v: int) -> int:
    return max(0, int(v))


def latest(conn, horizon: str = "") -> List[Dict[str, Any]]:
    sql = "SELECT * FROM horizon_forecast WHERE as_of=(SELECT MAX(as_of) FROM horizon_forecast"
    args: tuple = ()
    if horizon:
        sql += " WHERE horizon=?"
        args = (horizon,)
    sql += ")"
    if horizon:
        sql += " AND horizon=?"
        args = args + (horizon,)
    sql += " ORDER BY horizon"
    return _rows(conn, sql, args)


def vintages(conn, horizon: str = "", target_d: str = "", limit: int = 500) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM horizon_forecast WHERE 1=1"
    args: tuple = ()
    if horizon:
        sql += " AND horizon=?"
        args += (horizon,)
    if target_d:
        sql += " AND target_d=?"
        args += (str(target_d),)
    sql += " ORDER BY as_of DESC, horizon LIMIT ?"
    args += (int(limit),)
    return _rows(conn, sql, args)


def _actual_close(conn, d: str) -> float:
    try:
        r = conn.execute(
            "SELECT actual_close FROM daily_forecast_log WHERE d=? AND actual_close>0",
            (str(d),)).fetchone()
        if r:
            return float(r[0])
        r = conn.execute(
            "SELECT spot FROM futu_intraday_snapshot WHERE d=? AND spot>0 "
            "ORDER BY ts DESC LIMIT 1", (str(d),)).fetchone()
        return float(r[0]) if r else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def settle(conn, as_of: str = "") -> Dict[str, Any]:
    """Fill actuals on every past-target vintage (keeps the revision history)."""
    day = str(as_of or datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d"))
    rows = _rows(conn, "SELECT * FROM horizon_forecast WHERE target_d < ? "
                       "AND settled_at IS NULL", (day,))
    done = 0
    for r in rows:
        act = _actual_close(conn, r["target_d"])
        if act <= 0:
            continue
        err = (act - float(r["pred_close"])) / float(r["base"] or 1)
        hit = 1 if float(r["pred_low"]) <= act <= float(r["pred_high"]) else 0
        conn.execute(
            "UPDATE horizon_forecast SET actual_close=?, err_pct=?, hit=?, settled_at=? "
            "WHERE as_of=? AND horizon=? AND target_d=?",
            (act, err, hit, _now(), r["as_of"], r["horizon"], r["target_d"]))
        done += 1
    conn.commit()
    return {"as_of": day, "settled_vintages": done}


def track_record(conn) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for h in HORIZONS:
        rows = _rows(conn, "SELECT * FROM horizon_forecast WHERE horizon=? ORDER BY as_of", (h,))
        settled = [r for r in rows if r.get("settled_at")]
        targets = sorted({r["target_d"] for r in rows})
        hits = [r for r in settled if r.get("hit") is not None]
        errs = [abs(float(r["err_pct"] or 0)) for r in settled]
        # Does revising converge? first vs last vintage of each settled target.
        improve: List[float] = []
        for td in sorted({r["target_d"] for r in settled}):
            seq = [r for r in rows if r["target_d"] == td]
            if len(seq) >= 2:
                improve.append(abs(float(seq[0]["err_pct"] or 0))
                               - abs(float(seq[-1]["err_pct"] or 0)))
        out.append({
            "horizon": h, "vintages": len(rows), "targets": len(targets),
            "settled": len(settled),
            "hit_rate": (sum(int(r["hit"]) for r in hits) / len(hits)) if hits else None,
            "mae": (sum(errs) / len(errs)) if errs else None,
            "revision_improvement": (sum(improve) / len(improve)) if improve else None,
        })
    return out


def frame(conn, limit: int = 200):
    import pandas as pd
    return pd.DataFrame(vintages(conn, limit=limit))
