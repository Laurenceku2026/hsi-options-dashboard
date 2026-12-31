"""Read-only review: error attribution + two calibrated bands for the research arm.

This module creates NO table and writes NO production row.  It only reads
``daily_forecast_shadow`` (settled research-arm forecasts) and
``ziwei_attributes`` (hand-keyed labels), then derives:

  * per-day error rows (predicted high/low vs settled high/low),
  * attribute-grouped bias of the upper / lower band,
  * two calibrated bands (``safe`` / ``aggressive``) with walk-forward hit rates,
  * a CSV the friend can use for self-correction.

Design constraints (kept deliberately strict):

  * T+1 / no look-ahead: replay for day D only trains on settled days < D.
  * Sample gate: fewer than ``MIN_TRAIN`` training days => no band is produced;
    a group needs ``MIN_GROUP`` samples before its own bias is used, otherwise
    the global distribution is used and flagged as ``global``.
  * Research only: nothing here is written into a trading rule or the
    production ``daily_forecast_log``.
  * ``range_cover`` uses the same overlap definition as
    ``shadow_forecast.settle`` so the numbers stay comparable.
"""
from __future__ import annotations

import csv
import io
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Same hit threshold as shadow_forecast._COVER_HIT.
COVER_HIT = 0.80
MIN_TRAIN = 10
MIN_GROUP = 5
# Aggressive band is shrunk towards its centre by this factor.
SHRINK = 0.60
# A curve of shrink factors is reported rather than one "best" value: picking
# the prettiest hit rate on the same sample would be exactly the overfitting
# this panel is meant to expose.
SHRINKS = (0.85, 0.70, 0.60)
SAFE_Q_LO = 0.10
SAFE_Q_HI = 0.90

REVIEW_COLUMNS = (
    "d", "model", "pred_low", "pred_high", "actual_low", "actual_high",
    "hi_err", "lo_err", "band_width", "range_cover", "range_hit", "dir_hit",
    "attr_key", "attr_direction", "note",
)


def _rows(conn, sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, tuple(args)).fetchall()]


def quantile(values: Iterable[float], q: float) -> float:
    """Linear-interpolation quantile; 0.0 for an empty sample."""
    s = sorted(float(v) for v in values)
    if not s:
        return 0.0
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * min(1.0, max(0.0, float(q)))
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def attributes_by_day(conn) -> Dict[str, Dict[str, Any]]:
    """Collapse the day's hand-keyed rows into one grouping label.

    ``key`` is the sorted, de-duplicated set of attribute names; ``direction``
    is only set when every row on that day agrees (otherwise ``mixed``).
    A missing table on a fresh box is not an error.
    """
    try:
        rows = _rows(conn, "SELECT d, shichen, direction, attribute FROM ziwei_attributes")
    except Exception:  # noqa: BLE001 - table may not exist yet
        return {}
    by_day: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        d = str(r.get("d") or "")
        if not d:
            continue
        g = by_day.setdefault(d, {"key": "", "direction": "", "shichen": "",
                                  "labels": set(), "dirs": set()})
        name = str(r.get("attribute") or "").strip()
        if name:
            g["labels"].add(name)
        dv = str(r.get("direction") or "").strip()
        if dv:
            g["dirs"].add(dv)
        sc = str(r.get("shichen") or "").strip()
        if sc and not g["shichen"]:
            g["shichen"] = sc
    out: Dict[str, Dict[str, Any]] = {}
    for d, g in by_day.items():
        dirs = sorted(g["dirs"])
        out[d] = {
            "key": "|".join(sorted(g["labels"])),
            "direction": dirs[0] if len(dirs) == 1 else ("mixed" if dirs else ""),
            "shichen": g["shichen"],
        }
    return out


def error_rows(conn, arm: str = "v2", days: int = 120) -> List[Dict[str, Any]]:
    """Settled research-arm rows joined with per-day error and attribute labels.

    ``hi_err > 0`` means the upper band was too low; ``lo_err < 0`` means the
    lower band was too high (both = the band was too narrow on that side).
    """
    sql = """SELECT d, model, anchor, pred_high, pred_low, pred_close, pred_dir,
                    actual_high, actual_low, actual_close, dir_hit, range_hit,
                    range_cover, close_err, captured_at, settled_at
             FROM daily_forecast_shadow
             WHERE arm=? AND settled_at IS NOT NULL
               AND actual_high>0 AND actual_low>0 AND pred_high>0 AND pred_low>0
             ORDER BY d DESC LIMIT ?"""
    try:
        raw = _rows(conn, sql, (str(arm), int(days)))
    except Exception:  # noqa: BLE001 - research tables may be absent
        return []
    attrs = attributes_by_day(conn)
    out: List[Dict[str, Any]] = []
    for r in raw:
        a = attrs.get(str(r["d"]), {})
        r["hi_err"] = float(r["actual_high"]) - float(r["pred_high"])
        r["lo_err"] = float(r["actual_low"]) - float(r["pred_low"])
        r["band_width"] = float(r["pred_high"]) - float(r["pred_low"])
        r["actual_range"] = float(r["actual_high"]) - float(r["actual_low"])
        r["attr_key"] = a.get("key", "")
        r["attr_direction"] = a.get("direction", "")
        r["attr_shichen"] = a.get("shichen", "")
        out.append(r)
    return out


def _fit_block(rows: Sequence[Dict[str, Any]]) -> Dict[str, float]:
    hi = [r["hi_err"] for r in rows]
    lo = [r["lo_err"] for r in rows]
    return {
        "hi_q10": quantile(hi, SAFE_Q_LO), "hi_med": quantile(hi, 0.50),
        "hi_q90": quantile(hi, SAFE_Q_HI),
        "lo_q10": quantile(lo, SAFE_Q_LO), "lo_med": quantile(lo, 0.50),
        "lo_q90": quantile(lo, SAFE_Q_HI),
        "hi_bias": quantile(hi, 0.50), "lo_bias": quantile(lo, 0.50),
    }


def attribution(rows: Sequence[Dict[str, Any]], min_group: int = MIN_GROUP) -> Dict[str, Any]:
    """Median bias + tail quantiles overall, by attribute set and by direction."""
    out: Dict[str, Any] = {
        "n": len(rows), "enough": len(rows) >= MIN_TRAIN,
        "min_train": MIN_TRAIN, "min_group": min_group,
        "overall": _fit_block(rows) if rows else {},
        "by_attribute": [], "by_direction": [],
    }
    for field, target in (("attr_key", "by_attribute"),
                          ("attr_direction", "by_direction")):
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            k = str(r.get(field) or "")
            if k:
                groups.setdefault(k, []).append(r)
        recs = []
        for k, g in sorted(groups.items()):
            b = _fit_block(g)
            recs.append({"key": k, "n": len(g), "enough": len(g) >= min_group, **b})
        out[target] = recs
    return out


def fit(samples: Sequence[Dict[str, Any]], group_key: str = "",
        min_group: int = MIN_GROUP) -> Tuple[Dict[str, float], str]:
    """Choose the group's own distribution or fall back to the global one."""
    g = [r for r in samples
         if group_key and str(r.get("attr_key") or "") == group_key]
    if len(g) >= min_group:
        return _fit_block(g), "group"
    return _fit_block(samples), "global"


def bands(pred_low: float, pred_high: float, f: Dict[str, float],
          shrink: float = SHRINK) -> Dict[str, float]:
    """Two calibrated bands from a fitted error distribution.

    ``safe`` extends the forecast by the 10th/90th error quantiles (wider,
    near-must-hit); ``aggressive`` moves the centre by the median error and
    shrinks the width, capped at the original band's width so a large
    historical bias can never make it *wider* than the forecast it improves.
    """
    safe_lo = float(pred_low) + f["lo_q10"]
    safe_hi = float(pred_high) + f["hi_q90"]
    med_lo = float(pred_low) + f["lo_med"]
    med_hi = float(pred_high) + f["hi_med"]
    centre = (med_lo + med_hi) / 2.0
    k = min(1.0, max(0.0, float(shrink)))
    base_width = abs(float(pred_high) - float(pred_low))
    agg_width = min(abs(med_hi - med_lo) * k, base_width * k)
    agg_lo, agg_hi = centre - agg_width / 2.0, centre + agg_width / 2.0
    return {
        "safe_lo": min(safe_lo, safe_hi), "safe_hi": max(safe_lo, safe_hi),
        "aggressive_lo": min(agg_lo, agg_hi), "aggressive_hi": max(agg_lo, agg_hi),
        "safe_width": abs(safe_hi - safe_lo),
        "aggressive_width": abs(agg_hi - agg_lo),
    }


def cover(lo: float, hi: float, actual_lo: float, actual_hi: float) -> float:
    """Overlap fraction, matching ``shadow_forecast.settle``."""
    overlap = max(0.0, min(float(actual_hi), float(hi)) - max(float(actual_lo), float(lo)))
    return min(1.0, max(0.0, overlap / max(float(actual_hi) - float(actual_lo), 1e-9)))


def _acc() -> Dict[str, float]:
    return {"n": 0, "hit": 0, "cover_sum": 0.0, "width_sum": 0.0}


def _rate(a: Dict[str, float]) -> Dict[str, Any]:
    n = int(a["n"])
    return {"samples": n, "hit_rate": (a["hit"] / n) if n else None,
            "avg_cover": (a["cover_sum"] / n) if n else None,
            "avg_width": (a["width_sum"] / n) if n else None}


def replay(conn, arm: str = "v2", days: int = 120, min_train: int = MIN_TRAIN,
           shrink: float = SHRINK, shrinks: Sequence[float] = SHRINKS) -> Dict[str, Any]:
    """Walk-forward replay: day D uses only settled days strictly before D.

    ``shrinks`` reports a whole hit-rate / width trade-off curve so the reader
    picks their own risk level instead of us fitting one to the same sample.
    """
    rows = sorted(error_rows(conn, arm=arm, days=days), key=lambda r: str(r["d"]))
    out: Dict[str, Any] = {
        "arm": arm, "min_train": min_train, "shrink": shrink,
        "settled": len(rows), "tested": 0, "per_day": [],
        "safe": {}, "aggressive": {}, "baseline": {}, "shrinks": [],
    }
    acc = {"safe": _acc(), "aggressive": _acc(), "baseline": _acc()}
    for k in shrinks:
        acc[f"s{k}"] = _acc()
    for i, r in enumerate(rows):
        train = rows[:i]
        if len(train) < min_train:
            continue
        f, scope = fit(train, str(r.get("attr_key") or ""))
        b = bands(r["pred_low"], r["pred_high"], f, shrink)
        cur = {
            "d": r["d"], "attr_key": r.get("attr_key", ""), "scope": scope,
            "pred_low": r["pred_low"], "pred_high": r["pred_high"],
            "actual_low": r["actual_low"], "actual_high": r["actual_high"],
            **b,
        }
        for name, lo, hi in (
            ("safe", b["safe_lo"], b["safe_hi"]),
            ("aggressive", b["aggressive_lo"], b["aggressive_hi"]),
            ("baseline", float(r["pred_low"]), float(r["pred_high"])),
        ):
            c = cover(lo, hi, r["actual_low"], r["actual_high"])
            a = acc[name]
            a["n"] += 1
            a["hit"] += 1 if c >= COVER_HIT else 0
            a["cover_sum"] += c
            a["width_sum"] += abs(hi - lo)
            cur[f"{name}_cover"] = c
        for k in shrinks:
            bb = bands(r["pred_low"], r["pred_high"], f, k)
            c = cover(bb["aggressive_lo"], bb["aggressive_hi"],
                      r["actual_low"], r["actual_high"])
            a = acc[f"s{k}"]
            a["n"] += 1
            a["hit"] += 1 if c >= COVER_HIT else 0
            a["cover_sum"] += c
            a["width_sum"] += bb["aggressive_width"]
        out["per_day"].append(cur)
    out["tested"] = len(out["per_day"])
    for name in acc:
        out[name] = _rate(acc[name])
    out["shrinks"] = [{"shrink": k, **_rate(acc[f"s{k}"])} for k in shrinks]
    return out


def export_review_csv(rows: Iterable[Dict[str, Any]]) -> str:
    """BOM-prefixed CSV with an empty ``note`` column for self-correction."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(REVIEW_COLUMNS)
    for r in rows:
        w.writerow([
            r.get("d", ""), r.get("model", ""),
            _num(r.get("pred_low")), _num(r.get("pred_high")),
            _num(r.get("actual_low")), _num(r.get("actual_high")),
            _num(r.get("hi_err")), _num(r.get("lo_err")),
            _num(r.get("band_width")), _num(r.get("range_cover")),
            r.get("range_hit", ""), r.get("dir_hit", ""),
            r.get("attr_key", ""), r.get("attr_direction", ""), "",
        ])
    return "\ufeff" + buf.getvalue()


def _num(v: Any) -> str:
    try:
        return f"{float(v):.2f}"
    except (TypeError, ValueError):
        return ""
