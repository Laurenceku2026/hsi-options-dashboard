"""Research arm: a daily index RANGE from open interest x A/B/X flow.

WHY THIS EXISTS
----------------
The confirmed interpretation from the study material is that the most
accurate daily range comes from the CORRELATION between 未平倉合約 (open
interest) and the AB 盤 flow, judged once in the morning (~80% by experience),
and that the range should NOT be revised intraday.  The detailed derivation
is expected in a follow-up (2026-01-01), so this module deliberately implements
a *versioned, testable candidate*, not a claimed reproduction:

    MODEL_V0 = "oi-ab-range-v0" with effective_from = "2026-01-01"

When the detailed derivation arrives, add a new model version (or replace
``compute``) and replay both with ``evaluate`` / ``compare``; no production
rule has to be rewritten.  Until a version clears the sample threshold, the
production forecast keeps its original ``v1`` band (``HSI_DAILY_RANGE_SOURCE``).

CANDIDATE FORMULA (strictly prior-day data, no look-ahead)
---------------------------------------------------------
For target day ``d``, use the latest chain/flow day strictly before ``d``:

* Pick the expiry with the largest total OI (near-month proxy).
* OI-weighted 25th/75th percentile of strike prices -> ``oi_low``/``oi_high``
  (the concentrated OI zone; a wide 10/90 band spans thousands of points and
  cannot be a daily range).
* ``ab_bias = (A - B) / (A + B + X)`` from the latest A/B/X snapshot.
* ``corr`` = Pearson correlation between prior-day ``ab_bias`` and next-day
  spot return over the last ``lookback`` trading days (min 5 samples).
* ``shift = DRIFT_K * corr * ab_bias * (oi_high - oi_low)``
* ``range_low/high = oi_low/high + shift``

A low or unstable correlation therefore leaves the OI band almost untouched,
which is the conservative behaviour.  ``settle`` scores the band against the
real intraday high/low with the same coverage definition as ``daily_forecast``.

STRICT BOUNDARY: writes only ``research_oi_range``.  No trading signal, no
production forecast write, no change to account isolation or public pages.
"""
from __future__ import annotations

import math
import os
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from . import hkex_daily

MODEL_V0 = "oi-ab-range-v0"
EFFECTIVE_FROM = "2026-01-01"
RANGE_Q = 0.25  # concentrated OI zone; the exact quantile is a v0 candidate
DRIFT_K = 0.25
COVER_HIT = 0.80
LOOKBACK = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_oi_range (
    d TEXT NOT NULL,
    model TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    source_day TEXT,
    expiry TEXT,
    range_low REAL,
    range_high REAL,
    centre REAL,
    oi_low REAL,
    oi_high REAL,
    oi_centre REAL,
    ab_bias REAL,
    corr REAL,
    lookback INTEGER,
    actual_low REAL,
    actual_high REAL,
    range_hit INTEGER,
    range_cover REAL,
    note TEXT DEFAULT '',
    captured_at TEXT NOT NULL,
    settled_at TEXT,
    PRIMARY KEY (d, model)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_research_oi_range_settled
    ON research_oi_range (settled_at, d);
"""

INSERT_SQL = (
    "INSERT OR REPLACE INTO research_oi_range "
    "(d,model,effective_from,source_day,expiry,range_low,range_high,centre,"
    "oi_low,oi_high,oi_centre,ab_bias,corr,lookback,note,captured_at) "
    "VALUES (" + ",".join("?" * 16) + ")"
)


def connect(path=None):
    conn = hkex_daily.connect(path)
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def _rows(conn, sql: str, args=()) -> List[Dict[str, Any]]:
    cur = conn.execute(sql, tuple(args))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _f(v: Any) -> float:
    try:
        out = float(v)
    except (TypeError, ValueError):
        return 0.0
    return out if math.isfinite(out) else 0.0


def _weighted_quantile(strikes: List[float], weights: Dict[float, float], q: float) -> Optional[float]:
    total = sum(weights.values())
    if total <= 0:
        return None
    acc, target = 0.0, q * total
    for k in strikes:
        acc += weights[k]
        if acc >= target - 1e-9:
            return float(k)
    return float(strikes[-1])


def _latest_day(conn, table: str, d: str) -> str:
    rows = _rows(conn, f"SELECT MAX(d) AS d FROM {table} WHERE d < ?", (d,))
    return rows[0]["d"] or ""


def oi_distribution(conn, d: str) -> Dict[str, Any]:
    """OI-weighted strike band from the latest chain strictly before ``d``."""
    day = _latest_day(conn, "option_chain_daily", d)
    if not day:
        return {}
    by_expiry = _rows(
        conn,
        "SELECT expiry, SUM(oi) AS oi FROM option_chain_daily WHERE d=? "
        "GROUP BY expiry ORDER BY oi DESC LIMIT 1", (day,),
    )
    if not by_expiry:
        return {}
    expiry = by_expiry[0]["expiry"]
    rows = _rows(
        conn,
        "SELECT strike, cp, oi FROM option_chain_daily WHERE d=? AND expiry=?",
        (day, expiry),
    )
    w: Dict[float, float] = {}
    for r in rows:
        w[float(r["strike"])] = w.get(float(r["strike"]), 0.0) + max(_f(r["oi"]), 0.0)
    strikes = sorted(k for k in w if k > 0)
    if not strikes or sum(w.values()) <= 0:
        return {}
    lo = _weighted_quantile(strikes, w, RANGE_Q)
    hi = _weighted_quantile(strikes, w, 1.0 - RANGE_Q)
    centre = sum(k * w[k] for k in strikes) / sum(w.values())
    return {"source_day": day, "expiry": expiry, "oi_low": lo, "oi_high": hi,
            "oi_centre": centre, "oi_total": sum(w.values())}


def ab_bias(conn, d: str) -> float:
    """(A-B)/(A+B+X) from the latest A/B/X snapshot strictly before ``d``."""
    day = _latest_day(conn, "abx_daily_snapshot", d)
    if not day:
        return 0.0
    r = _rows(
        conn,
        "SELECT COALESCE(SUM(a_turnover),0) a, COALESCE(SUM(b_turnover),0) b, "
        "COALESCE(SUM(x_turnover),0) x FROM abx_daily_snapshot WHERE d=?", (day,),
    )[0]
    total = _f(r["a"]) + _f(r["b"]) + _f(r["x"])
    return max(-1.0, min(1.0, (_f(r["a"]) - _f(r["b"])) / total)) if total > 0 else 0.0


def daily_closes(conn, limit: int = 120) -> Dict[str, float]:
    """Last 5-minute spot of each day, used for the correlation sample."""
    rows = _rows(
        conn,
        "SELECT d, MIN(ts) AS first_ts FROM futu_intraday_snapshot "
        "WHERE spot>0 GROUP BY d ORDER BY d DESC LIMIT ?", (int(limit),),
    )
    out: Dict[str, float] = {}
    for r in rows:
        c = _rows(
            conn,
            "SELECT spot FROM futu_intraday_snapshot WHERE d=? AND ts="
            "(SELECT MAX(ts) FROM futu_intraday_snapshot WHERE d=?) LIMIT 1",
            (r["d"], r["d"]),
        )
        if c:
            out[r["d"]] = _f(c[0]["spot"])
    return out


def _pearson(xs: List[float], ys: List[float]) -> float:
    n = len(xs)
    if n < 5:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx > 0 and dy > 0 else 0.0


def correlation(conn, d: str, lookback: int = LOOKBACK) -> float:
    """Pearson r between prior-day A/B/X bias and that day's spot return."""
    closes = daily_closes(conn, limit=lookback + 5)
    days = sorted(k for k in closes if k < d)[-lookback - 1:]
    xs: List[float] = []
    ys: List[float] = []
    for i in range(1, len(days)):
        prev, cur = days[i - 1], days[i]
        if closes[prev] <= 0:
            continue
        xs.append(ab_bias(conn, cur))
        ys.append((closes[cur] - closes[prev]) / closes[prev])
    return max(-1.0, min(1.0, _pearson(xs, ys)))


def compute(conn, d: str, *, lookback: int = LOOKBACK,
            model: str = MODEL_V0) -> Dict[str, Any]:
    """Pure-ish calculation of one day's candidate range (reads history only)."""
    oi = oi_distribution(conn, d)
    if not oi or oi["oi_low"] is None or oi["oi_high"] is None:
        return {"d": d, "model": model, "ready": False, "note": "no OI distribution"}
    bias = ab_bias(conn, d)
    corr = correlation(conn, d, lookback)
    shift = DRIFT_K * corr * bias * (oi["oi_high"] - oi["oi_low"])
    return {
        "d": d, "model": model, "effective_from": EFFECTIVE_FROM, "ready": True,
        "source_day": oi["source_day"], "expiry": oi["expiry"],
        "range_low": oi["oi_low"] + shift, "range_high": oi["oi_high"] + shift,
        "centre": oi["oi_centre"] + shift,
        "oi_low": oi["oi_low"], "oi_high": oi["oi_high"],
        "oi_centre": oi["oi_centre"],
        "ab_bias": bias, "corr": corr, "lookback": lookback,
        "note": "versioned candidate; detailed derivation pending",
    }


def save(conn, rec: Dict[str, Any]) -> None:
    conn.execute(INSERT_SQL, (
        rec["d"], rec["model"], rec.get("effective_from", EFFECTIVE_FROM),
        rec.get("source_day"), rec.get("expiry"),
        rec.get("range_low"), rec.get("range_high"), rec.get("centre"),
        rec.get("oi_low"), rec.get("oi_high"), rec.get("oi_centre"),
        rec.get("ab_bias"), rec.get("corr"), rec.get("lookback"),
        rec.get("note", ""), _now(),
    ))
    conn.commit()


def backfill(conn, start: str, end: str, *, model: str = MODEL_V0,
            lookback: int = LOOKBACK) -> Dict[str, Any]:
    days = [r["d"] for r in _rows(
        conn, "SELECT DISTINCT d FROM option_chain_daily WHERE d BETWEEN ? AND ? ORDER BY d",
        (start, end),
    )]
    written = ready = 0
    errors: List[str] = []
    for d in days:
        try:
            rec = compute(conn, d, lookback=lookback, model=model)
            if rec["ready"]:
                save(conn, rec)
                written += 1
                ready += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{d}: {type(exc).__name__}: {str(exc)[:120]}")
    return {"model": model, "start": start, "end": end, "days": len(days),
            "written": written, "ready": ready, "errors": errors}


def _actuals(conn, d: str) -> tuple:
    """Real intraday low/high: live 5-min snapshot first, research bars second."""
    r = _rows(
        conn,
        "SELECT MIN(spot) lo, MAX(spot) hi FROM futu_intraday_snapshot "
        "WHERE d=? AND spot>0", (d,),
    )[0]
    lo, hi = _f(r["lo"]), _f(r["hi"])
    if min(lo, hi) > 0:
        return lo, hi
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_bar_5m'"
    ).fetchone():
        r = _rows(
            conn,
            "SELECT MIN(close) lo, MAX(close) hi FROM research_bar_5m "
            "WHERE code=? AND ts LIKE ?", ("HK.800000", d + "%"),
        )[0]
        lo, hi = _f(r["lo"]), _f(r["hi"])
    return lo, hi


def settle(conn, d: str, *, model: str = MODEL_V0,
           actual_low: Optional[float] = None,
           actual_high: Optional[float] = None) -> Dict[str, Any]:
    row = _rows(conn, "SELECT * FROM research_oi_range WHERE d=? AND model=?", (d, model))
    if not row:
        return {"d": d, "status": "no_range"}
    r = row[0]
    if actual_low is None or actual_high is None:
        actual_low, actual_high = _actuals(conn, d)
    lo, hi = float(actual_low), float(actual_high)
    if min(lo, hi) <= 0:
        return {"d": d, "status": "no_actual"}
    p_lo, p_hi = float(r["range_low"]), float(r["range_high"])
    overlap = max(0.0, min(hi, p_hi) - max(lo, p_lo))
    cover = max(0.0, min(1.0, overlap / max(hi - lo, 1e-9)))
    conn.execute(
        "UPDATE research_oi_range SET actual_low=?, actual_high=?, "
        "range_hit=?, range_cover=?, settled_at=? WHERE d=? AND model=?",
        (lo, hi, 1 if cover >= COVER_HIT else 0, cover, _now(), d, model),
    )
    conn.commit()
    return {"d": d, "status": "ok", "range_hit": 1 if cover >= COVER_HIT else 0,
            "range_cover": cover}


def settle_pending(conn, *, model: str = MODEL_V0, limit: int = 500) -> Dict[str, Any]:
    rows = _rows(
        conn,
        "SELECT d FROM research_oi_range WHERE model=? AND settled_at IS NULL "
        "ORDER BY d LIMIT ?", (model, limit),
    )
    done = 0
    for r in rows:
        if settle(conn, r["d"], model=model)["status"] == "ok":
            done += 1
    return {"model": model, "settled": done, "pending": len(rows)}


def evaluate(conn, *, model: str = MODEL_V0, days: int = 120) -> Dict[str, Any]:
    rows = _rows(
        conn,
        "SELECT * FROM research_oi_range WHERE model=? AND settled_at IS NOT NULL "
        "ORDER BY d DESC LIMIT ?", (model, int(days)),
    )
    n = len(rows)
    pred_w = sum(float(r["range_high"]) - float(r["range_low"])
                 for r in rows if r["range_high"] is not None)
    act_w = sum(float(r["actual_high"] or 0) - float(r["actual_low"] or 0)
                for r in rows if r["actual_high"] is not None)
    return {
        "model": model, "samples": n,
        "range_hit_rate": sum(int(r["range_hit"] or 0) for r in rows) / n if n else None,
        "avg_range_cover": sum(float(r["range_cover"] or 0) for r in rows) / n if n else None,
        "avg_width": pred_w / n if n else None,
        "avg_actual_width": act_w / n if n else None,
        # A very wide band trivially covers every day; this ratio makes that
        # visible so a 100% hit rate is never mistaken for accuracy.
        "width_ratio": pred_w / act_w if act_w > 0 else None,
    }


def compare(conn, *, days: int = 120) -> Dict[str, Any]:
    """Replay the OI arm against the VCD turnover arm on the same settled days."""
    oi = _rows(
        conn,
        "SELECT d, range_low, range_high, range_cover, range_hit "
        "FROM research_oi_range WHERE model=? AND settled_at IS NOT NULL "
        "ORDER BY d DESC LIMIT ?", (MODEL_V0, int(days)),
    )
    has_vcd = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_vcd'"
    ).fetchone()
    vcd = {r["d"]: r for r in _rows(
        conn,
        "SELECT d, range_low, range_high FROM research_vcd "
        "WHERE expiry='ALL' AND ready=1", (),
    )} if has_vcd else {}
    arms = {"oi_ab": [], "vcd": []}
    for r in oi:
        d = r["d"]
        lo, hi = _actuals(conn, d)
        if min(lo, hi) <= 0:
            continue
        for arm, low, high in (
            ("oi_ab", _f(r["range_low"]), _f(r["range_high"])),
            ("vcd", _f(vcd.get(d, {}).get("range_low")), _f(vcd.get(d, {}).get("range_high"))),
        ):
            if high <= low:
                continue
            cover = max(0.0, min(1.0, max(0.0, min(hi, high) - max(lo, low)) / (hi - lo)))
            arms[arm].append((cover, (high - low) / (hi - lo)))
    out = {"samples": len(arms["oi_ab"]), "arms": {}}
    for arm, pairs in arms.items():
        n = len(pairs)
        out["arms"][arm] = {
            "samples": n,
            "avg_cover": sum(p[0] for p in pairs) / n if n else None,
            "hit_rate": sum(1 for p in pairs if p[0] >= COVER_HIT) / n if n else None,
            "avg_width_ratio": sum(p[1] for p in pairs) / n if n else None,
        }
    return out


def coverage(conn) -> Dict[str, Any]:
    row = conn.execute(
        "SELECT COUNT(*) n, MIN(d) a, MAX(d) b, "
        "SUM(CASE WHEN settled_at IS NOT NULL THEN 1 ELSE 0 END) s FROM research_oi_range"
    ).fetchone()
    return {"rows": row[0], "first_day": row[1], "last_day": row[2], "settled": row[3] or 0}
