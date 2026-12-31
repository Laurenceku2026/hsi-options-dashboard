"""Walk-forward backtest of the daily forecast log.

``daily_forecast_log`` is already a point-in-time, out-of-sample record: every
row was written PRE-OPEN using only T-1 and earlier data
(``daily_forecast.build_features``) and settled after the close. Replaying the
settled rows therefore needs no re-fitting and cannot leak future data.

The ``features`` column holds the FROZEN pre-open inputs (last_close,
realized_range_pct, flow_a / flow_b / flow_x, bias). That makes two legitimate
kinds of "parameters" possible without any look-ahead:
  1. Filters / groupings on T-1 A/B/X and their day-over-day change
     (``add_flow_features`` / ``filter_rows`` / ``group_summary``).
  2. A counterfactual re-computation of the prediction with different A/B/X
     weights and model constants (``counterfactual_rows``), scored against the
     SAME actuals. This is an IN-SAMPLE parameter scan, not an optimisation
     result: tuning on the same small sample is exactly the data-snooping trap,
     so the UI labels it as such and keeps the untouched baseline next to it.

This module is stdlib-only (no Streamlit, no pandas) so the arithmetic can be
unit-tested. It deliberately does NOT:
  * price options or apply sim_engine rules,
  * charge commission / slippage / margin,
  * use today's forecast to trade a past window (that would be look-ahead).
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

# Below this many settled days the numbers are descriptive only.
MIN_SAMPLES = 20
BIAS_EPS = 0.10        # |bias| below this = balanced A/B
X_HEAVY = 0.50         # X share above this = neutral-flow dominated
DELTA_EPS = 0.01       # |d_bias| below this = unchanged
_DIR_POSITION = {"up": 1.0, "down": -1.0, "flat": 0.0}

_SETTLED_SQL = """
SELECT d, model, anchor, pred_high, pred_low, pred_close, pred_dir,
       actual_high, actual_low, actual_close, dir_hit, range_hit,
       range_cover, close_err, features, captured_at, settled_at
FROM daily_forecast_log
WHERE settled_at IS NOT NULL AND actual_close IS NOT NULL AND anchor > 0
"""


def settled_rows(conn, limit: int = 250, model: Optional[str] = None) -> List[Dict[str, Any]]:
    """Latest ``limit`` settled rows in chronological order."""
    sql = _SETTLED_SQL
    args: List[Any] = []
    if model:
        sql += " AND model = ?"
        args.append(str(model))
    sql += " ORDER BY d DESC LIMIT ?"
    args.append(int(limit))
    return [dict(r) for r in reversed(conn.execute(sql, tuple(args)).fetchall())]


def _f(value: Any, default: float = 0.0) -> float:
    try:
        v = float(value)
        return v if v == v else default  # NaN guard
    except (TypeError, ValueError):
        return default


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def parse_features(row: Dict[str, Any]) -> Dict[str, float]:
    """Frozen T-1 flow inputs, never recomputed from later data."""
    raw: Any = row.get("features")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    a, b, x = _f(raw.get("flow_a")), _f(raw.get("flow_b")), _f(raw.get("flow_x"))
    total = a + b + x
    bias = (a - b) / total if total > 0 else _f(raw.get("bias"))
    return {
        "flow_a": a, "flow_b": b, "flow_x": x,
        "bias": _clip(bias, -1.0, 1.0),
        "x_share": (x / total) if total > 0 else 0.0,
        "last_close": _f(raw.get("last_close")),
        "realized_range_pct": _f(raw.get("realized_range_pct"), 0.012),
    }


def add_flow_features(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Attach T-1 A/B/X, X share and the bias change vs the prior settled day."""
    out: List[Dict[str, Any]] = []
    prev: Optional[float] = None
    for r in rows:
        d = dict(r)
        f = parse_features(r)
        d.update(f)
        bias = f["bias"]
        d["d_bias"] = (bias - prev) if prev is not None else 0.0
        prev = bias
        d["flow_state"] = (
            "a" if bias > BIAS_EPS else ("b" if bias < -BIAS_EPS else "balanced")
        )
        d["x_state"] = "heavy" if f["x_share"] > X_HEAVY else "light"
        delta = d["d_bias"]
        d["change_state"] = (
            "up" if delta > DELTA_EPS else ("down" if delta < -DELTA_EPS else "flat")
        )
        out.append(d)
    return out


def filter_rows(rows: Iterable[Dict[str, Any]], *, flow: str = "all",
                x: str = "all", change: str = "all") -> List[Dict[str, Any]]:
    """Pre-declared buckets only; no free threshold tuning on the sample."""
    def keep(r: Dict[str, Any]) -> bool:
        return (flow in ("all", r.get("flow_state"))
                and x in ("all", r.get("x_state"))
                and change in ("all", r.get("change_state")))
    return [r for r in rows if keep(r)]


def group_summary(rows: Iterable[Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
    """Replay metrics split by one flow dimension (A/B state, X share, change)."""
    src = list(rows)
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in src:
        groups.setdefault(str(r.get(key) or "-"), []).append(r)
    out = []
    for name in sorted(groups):
        res = replay(groups[name])
        out.append({
            "group": name, "days": res["samples"],
            "dir_hit": res["dir_hit_rate"],
            "avg_range_cover": res["avg_range_cover"],
            "mae_close": res["mae_close"],
            "strategy_pct": res["strategy_return_pct"],
            "sample_ok": res["sample_ok"],
        })
    return out


def counterfactual_rows(rows: Iterable[Dict[str, Any]], *, w_a: float = 1.0,
                        w_b: float = 1.0, w_x: float = 1.0,
                        delta_gain: float = 0.0, dir_eps: float = 0.08,
                        drift_k: float = 0.25, range_scale: float = 1.0,
                        cover_hit: float = 0.80) -> List[Dict[str, Any]]:
    """Re-derive predictions from frozen T-1 features with different parameters.

    Same structure as ``daily_forecast.forecast_from_features`` / ``settle``,
    so the baseline and the counterfactual are directly comparable. No actual
    outcome is used to build the prediction, only to score it.
    """
    out: List[Dict[str, Any]] = []
    for r in rows:
        f = parse_features(r)
        last = f["last_close"] or _f(r.get("anchor"))
        if last <= 0:
            continue
        w = (max(0.0, w_a) * f["flow_a"], max(0.0, w_b) * f["flow_b"],
             max(0.0, w_x) * f["flow_x"])
        total = w[0] + w[1] + w[2]
        bias = (w[0] - w[1]) / total if total > 0 else f["bias"]
        bias = _clip(bias + float(delta_gain) * _f(r.get("d_bias")), -1.0, 1.0)
        realized = _clip(f["realized_range_pct"] or 0.012, 0.004, 0.06)
        range_pct = _clip(realized * (1.0 + 0.3 * abs(bias)) * float(range_scale),
                          0.004, 0.08)
        center = last * (1.0 + float(drift_k) * bias * range_pct)
        half = range_pct * last / 2.0
        direction = (
            "up" if bias > float(dir_eps)
            else ("down" if bias < -float(dir_eps) else "flat")
        )
        close = _f(r.get("actual_close"))
        hi = _f(r.get("actual_high"))
        lo = _f(r.get("actual_low"))
        eps = 0.15 * range_pct * last
        actual_dir = (
            "up" if close - last > eps else ("down" if close - last < -eps else "flat")
        )
        overlap = max(0.0, min(hi, center + half) - max(lo, center - half))
        cover = _clip(overlap / max(hi - lo, 1e-9), 0.0, 1.0) if hi > 0 else 0.0
        d = dict(r)
        d.update({
            "anchor": last,
            "pred_high": center + half,
            "pred_low": center - half,
            "pred_close": center,
            "pred_dir": direction,
            "bias": bias,
            "range_pct": range_pct,
            "dir_hit": int(direction == actual_dir),
            "range_hit": int(cover >= float(cover_hit)),
            "range_cover": cover,
            "close_err": (close - center) / last,
        })
        out.append(d)
    return out


def replay(rows: Iterable[Dict[str, Any]], min_samples: int = MIN_SAMPLES) -> Dict[str, Any]:
    """Pure day-by-day replay. Returns summary + per-day rows + equity path."""
    src = list(rows)
    out: Dict[str, Any] = {
        "samples": 0, "per_day": [], "equity_path": [],
        "dir_hit_rate": None, "range_hit_rate": None, "avg_range_cover": None,
        "mae_close": None, "strategy_return_pct": None,
        "benchmark_return_pct": None, "excess_return_pct": None,
        "win_rate": None, "max_drawdown_pct": None, "flat_days": 0,
        "sample_ok": False, "min_samples": int(min_samples),
    }
    if not src:
        return out

    equity = 1.0
    benchmark = 1.0
    peak = 1.0
    max_dd = 0.0
    per_day: List[Dict[str, Any]] = []
    path: List[Dict[str, Any]] = []
    wins = traded = flat = 0
    dir_hits = range_hits = cover = err = 0.0

    for r in src:
        anchor = _f(r.get("anchor"))
        close = _f(r.get("actual_close"))
        if anchor <= 0 or close <= 0:
            continue
        ret = (close - anchor) / anchor
        direction = str(r.get("pred_dir") or "flat").lower()
        pos = _DIR_POSITION.get(direction, 0.0)
        pnl = pos * ret
        equity *= (1.0 + pnl)
        benchmark *= (1.0 + ret)
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1.0)
        if pos == 0.0:
            flat += 1
        else:
            traded += 1
            wins += int(pnl > 0)
        dir_hits += _f(r.get("dir_hit"))
        range_hits += _f(r.get("range_hit"))
        cover += _f(r.get("range_cover"))
        err += abs(_f(r.get("close_err")))
        row = {
            "d": str(r.get("d") or ""),
            "model": str(r.get("model") or ""),
            "pred_dir": direction,
            "anchor": anchor,
            "pred_low": _f(r.get("pred_low")),
            "pred_high": _f(r.get("pred_high")),
            "actual_close": close,
            "actual_low": _f(r.get("actual_low")),
            "actual_high": _f(r.get("actual_high")),
            "ret_pct": ret * 100.0,
            "position": pos,
            "pnl_pct": pnl * 100.0,
            "equity": equity,
            "benchmark": benchmark,
            "dir_hit": int(_f(r.get("dir_hit"))),
            "range_hit": int(_f(r.get("range_hit"))),
            "range_cover": _f(r.get("range_cover")),
            "close_err": _f(r.get("close_err")),
            "flow_a": _f(r.get("flow_a")), "flow_b": _f(r.get("flow_b")),
            "flow_x": _f(r.get("flow_x")), "bias": _f(r.get("bias")),
            "x_share": _f(r.get("x_share")), "d_bias": _f(r.get("d_bias")),
            "flow_state": str(r.get("flow_state") or ""),
            "x_state": str(r.get("x_state") or ""),
            "change_state": str(r.get("change_state") or ""),
        }
        per_day.append(row)
        path.append({"d": row["d"], "equity": equity, "benchmark": benchmark})

    n = len(per_day)
    if not n:
        return out
    out.update({
        "samples": n,
        "per_day": per_day,
        "equity_path": path,
        "dir_hit_rate": dir_hits / n,
        "range_hit_rate": range_hits / n,
        "avg_range_cover": cover / n,
        "mae_close": err / n,
        "strategy_return_pct": (equity - 1.0) * 100.0,
        "benchmark_return_pct": (benchmark - 1.0) * 100.0,
        "excess_return_pct": (equity - benchmark) * 100.0,
        "win_rate": (wins / traded) if traded else None,
        "max_drawdown_pct": max_dd * 100.0,
        "flat_days": flat,
        "sample_ok": n >= int(min_samples),
    })
    return out
