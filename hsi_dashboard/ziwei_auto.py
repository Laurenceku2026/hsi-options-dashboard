"""Data-driven auto suggestions for the twelve-palace cross-check.

Deterministic rules only: no chart casting, no birth data, no LLM. Eight
palaces with a real data counterpart receive a suggestion; the remaining
four stay manual on purpose (no data -> no invented label).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

from hsi_dashboard.technical import enrich_technicals
from hsi_dashboard.turnover_flow import build_flow_frame, flow_totals, net_table

AUTO_PALACES = (
    "ming", "wealth", "career", "travel", "friends", "health", "property", "fortune"
)
MANUAL_PALACES = ("siblings", "spouse", "children", "parents")
GOOD = "ziwei_mood_good"
BAD = "ziwei_mood_bad"
WAIT = "ziwei_mood_wait"
NEUTRAL = "ziwei_mood_neutral"


def _last_technicals(kline: Optional[pd.DataFrame]) -> Dict[str, float]:
    if kline is None or kline.empty:
        return {}
    try:
        tk = enrich_technicals(kline)
    except Exception:
        return {}
    if tk.empty:
        return {}
    row = tk.iloc[-1]
    out: Dict[str, float] = {}
    for key in ("close", "sma89", "rsi14", "hist"):
        try:
            out[key] = float(row.get(key, float("nan")))
        except (TypeError, ValueError):
            out[key] = float("nan")
    return out


def _board_flow(df: pd.DataFrame, buy_ratio: float, value_col: str, step: float) -> Dict[str, float]:
    flow = build_flow_frame(df, buy_ratio, value_col=value_col, strike_step=step)
    totals = flow_totals(flow)
    denom = totals["bullish"] + totals["bearish"] + totals["neutral"]
    bull_share = 100.0 * totals["bullish"] / denom if denom else 0.0
    net = net_table(flow)
    lc_sp = float(net["lc_sp"].sum()) if not net.empty else 0.0
    return {"bull_share": bull_share, "lc_sp": lc_sp, "valid": denom > 0}


def build_ziwei_suggestions(
    *,
    processed: List[pd.DataFrame],
    walls_list: list,
    resonance_aligned: bool,
    kline: pd.DataFrame,
    spot: float,
    value_col: str = "turnover",
    buy_ratio: float = 0.5,
    strike_step: float = 200.0,
    tick_summary: Optional[Dict[str, int]] = None,
    session_ok: bool = True,
    has_delta_oi: bool = True,
) -> Dict[str, Any]:
    """Map the four dashboard dimensions onto eight palace tags.

    Returns ``rows`` (palace / suggested label key / metric label key / value),
    ``suggestions`` (palace -> label key), ``posture`` and ``counts``.
    """
    flows = [_board_flow(df, buy_ratio, value_col, strike_step) for df in processed]
    primary = flows[0] if flows else {"bull_share": 0.0, "lc_sp": 0.0}
    shares = [f["bull_share"] for f in flows]
    divergence = (max(shares) - min(shares)) if shares else 0.0

    tech = _last_technicals(kline)
    rsi = tech.get("rsi14", float("nan"))
    close = tech.get("close", float("nan"))
    sma = tech.get("sma89", float("nan"))
    hist = tech.get("hist", float("nan"))
    trend_ok = not any(pd.isna(x) for x in (close, sma, hist))
    rsi_valid = not pd.isna(rsi)

    tick = tick_summary or {}
    real = int(tick.get("real", 0))
    total = int(tick.get("total", 0))
    cover = 100.0 * real / total if total else 0.0

    walls = walls_list[0] if walls_list else None
    res = getattr(walls, "nearest_resistance", None) if walls else None
    sup = getattr(walls, "nearest_support", None) if walls else None
    dist_res = (float(res) - spot) if res else float("nan")
    dist_sup = (spot - float(sup)) if sup else float("nan")

    def yn(flag: bool) -> str:
        return "Y" if flag else "N"

    rows: List[Dict[str, Any]] = []
    labels: Dict[str, str] = {}

    def add(
        palace: str,
        label: str,
        value: str,
        *,
        ready: bool = True,
        reason: str = "",
    ) -> None:
        """Record a palace tag plus its data-readiness status.

        ``ready=False`` means the underlying data is missing, so the tag is
        *not trusted* and must appear in the missing-data list. A neutral
        signal with complete data stays ``ready=True`` (WAIT is not a gap).
        """
        labels[palace] = label
        rows.append(
            {
                "palace": palace,
                "suggested": label,
                "metric": f"ziwei_m_{palace}",
                "value": value,
                "ready": bool(ready),
                "reason": reason,
            }
        )

    add(
        "ming",
        GOOD if (resonance_aligned and session_ok) else WAIT,
        f"resonance {yn(resonance_aligned)} / 9:30 {yn(session_ok)}",
    )

    bull = primary["bull_share"]
    lc_sp = primary["lc_sp"]
    flow_ok = bool(primary.get("valid", True))
    if not flow_ok:
        wealth = WAIT
    elif bull >= 55.0 and lc_sp > 0:
        wealth = GOOD
    elif bull <= 45.0 or lc_sp < 0:
        wealth = BAD
    else:
        wealth = WAIT
    add(
        "wealth",
        wealth,
        f"{bull:.1f}% / LC-SP {lc_sp:+,.0f}",
        ready=flow_ok,
        reason="" if flow_ok else "ziwei_r_no_flow",
    )

    if trend_ok:
        if close > sma and hist > 0:
            career = GOOD
        elif close < sma and hist < 0:
            career = BAD
        else:
            career = WAIT
        career_value = f"{close:,.0f} / SMA89 {sma:,.0f} / MACD {hist:+.1f}"
    else:
        career = WAIT
        career_value = "no data"
    add(
        "career",
        career,
        career_value,
        ready=trend_ok,
        reason="" if trend_ok else "ziwei_r_no_tech",
    )

    div_ok = bool(shares)
    add(
        "travel",
        GOOD if (div_ok and divergence <= 8.0) else WAIT,
        f"{divergence:.1f} pp",
        ready=div_ok,
        reason="" if div_ok else "ziwei_r_no_flow",
    )

    if total <= 0:
        friends_reason = "ziwei_r_no_tick"
    elif cover < 70.0:
        friends_reason = "ziwei_r_low_cover"
    else:
        friends_reason = ""
    add(
        "friends",
        GOOD if not friends_reason else WAIT,
        f"{cover:.0f}% ({real}/{total})",
        ready=not friends_reason,
        reason=friends_reason,
    )

    # Missing data is NOT a bearish signal: it becomes "insufficient data".
    if not rsi_valid:
        health_label = WAIT
        health_reason = "ziwei_r_no_rsi"
    elif not has_delta_oi:
        health_label = WAIT
        health_reason = "ziwei_r_no_doi"
    elif rsi > 70.0 or rsi < 30.0:
        health_label = BAD
        health_reason = ""
    else:
        health_label = GOOD
        health_reason = ""
    rsi_text = f"{rsi:.1f}" if rsi_valid else "n/a"
    add(
        "health",
        health_label,
        f"RSI {rsi_text} / dOI {yn(has_delta_oi)}",
        ready=not health_reason,
        reason=health_reason,
    )

    walls_ok = res is not None and sup is not None
    in_range = walls_ok and dist_res > 200.0 and dist_sup > 200.0
    add(
        "property",
        GOOD if in_range else WAIT,
        f"up {dist_res:.0f} / down {dist_sup:.0f} pt" if walls_ok else "no walls",
        ready=walls_ok,
        reason="" if walls_ok else "ziwei_r_no_walls",
    )

    good = sum(1 for v in labels.values() if v == GOOD)
    bad = sum(1 for v in labels.values() if v == BAD)
    if good >= 3 and bad == 0:
        fortune = GOOD
    elif bad >= 2 or good <= 1:
        fortune = BAD
    else:
        fortune = WAIT
    ready_so_far = sum(1 for r in rows if r["ready"])
    fortune_ready = ready_so_far >= 5
    add(
        "fortune",
        fortune,
        f"{good}/7 good, {bad}/7 bad",
        ready=fortune_ready,
        reason="" if fortune_ready else "ziwei_r_partial",
    )

    good_all = sum(1 for v in labels.values() if v == GOOD)
    bad_all = sum(1 for v in labels.values() if v == BAD)
    guard = (
        labels["health"] == BAD
        or labels["wealth"] == BAD
        or (labels["travel"] == WAIT and labels["career"] == BAD)
    )
    if guard:
        posture = "guard"
    elif good_all >= 5 and bad_all == 0:
        posture = "push"
    else:
        posture = "steady"

    missing = [
        {"palace": r["palace"], "reason": r["reason"]}
        for r in rows
        if not r["ready"]
    ]
    return {
        "rows": rows,
        "suggestions": labels,
        "posture": posture,
        "counts": {"good": good_all, "bad": bad_all},
        "readiness": {
            "ready": len(rows) - len(missing),
            "total": len(rows),
            "missing": missing,
        },
    }
