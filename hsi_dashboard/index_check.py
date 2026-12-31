"""Today's index check: the number the app predicted vs the number the market printed.

Read-only by design: ``daily_forecast_log`` already holds the pre-open forecast
published at ~09:16 HK, and ``futu_intraday_snapshot`` holds the live 5-minute
spot samples.  This module never recomputes a forecast and never touches a
trading rule; it only puts both numbers next to each other so a miss is visible
instead of being hidden inside a chart.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

import streamlit as st

from . import daily_forecast
from .i18n import t


def state(conn, d: str = "") -> Dict[str, Any]:
    """Pure read of the day's forecast + live spot (no Streamlit)."""
    out: Dict[str, Any] = {
        "d": str(d or ""), "has_forecast": False, "has_spot": False,
        "anchor": 0.0, "pred_high": 0.0, "pred_low": 0.0,
        "pred_close": 0.0, "pred_dir": "", "model": "", "captured_at": "",
        "spot": 0.0, "actual_high": 0.0, "actual_low": 0.0,
        "last_ts": "", "bars": 0,
        "in_band": False, "gap_to_band": 0.0, "vs_pred_close": 0.0,
        "night_last": 0.0, "night_first": 0.0, "night_bars": 0,
        "has_shadow": False, "shadow_model": "", "shadow_pred_high": 0.0,
        "shadow_pred_low": 0.0, "shadow_pred_close": 0.0,
        "shadow_gap_pts": 0.0, "shadow_night_bars": 0,
        "shadow_night_source": "", "shadow_night_last": 0.0,
        "shadow_in_band": False,
    }
    day = str(d or "")
    if not day:
        row = conn.execute("SELECT MAX(d) FROM futu_intraday_snapshot").fetchone()
        day = str(row[0] or "") if row else ""
    if not day:
        row = conn.execute("SELECT MAX(d) FROM daily_forecast_log").fetchone()
        day = str(row[0] or "") if row else ""
    out["d"] = day
    if not day:
        return out

    fc = conn.execute(
        "SELECT model, anchor, pred_high, pred_low, pred_close, pred_dir, captured_at "
        "FROM daily_forecast_log WHERE d=?", (day,)).fetchone()
    if fc:
        f = dict(fc) if not isinstance(fc, dict) else fc
        out.update({
            "has_forecast": True, "model": f.get("model") or "",
            "anchor": float(f.get("anchor") or 0),
            "pred_high": float(f.get("pred_high") or 0),
            "pred_low": float(f.get("pred_low") or 0),
            "pred_close": float(f.get("pred_close") or 0),
            "pred_dir": f.get("pred_dir") or "", "captured_at": f.get("captured_at") or "",
        })

    r = conn.execute(
        "SELECT MIN(spot) lo, MAX(spot) hi, COUNT(*) n, MAX(ts) last_ts "
        "FROM futu_intraday_snapshot WHERE d=? AND spot>0", (day,)).fetchone()
    if r:
        rr = dict(r) if not isinstance(r, dict) else r
        hi, lo = float(rr.get("hi") or 0), float(rr.get("lo") or 0)
        if hi > 0:
            last = conn.execute(
                "SELECT spot FROM futu_intraday_snapshot WHERE d=? AND spot>0 "
                "ORDER BY ts DESC LIMIT 1", (day,)).fetchone()
            out.update({
                "has_spot": True, "spot": float(last[0]) if last else hi,
                "actual_high": hi, "actual_low": lo,
                "last_ts": str(rr.get("last_ts") or ""), "bars": int(rr.get("n") or 0),
            })

    try:
        n = conn.execute(
            "SELECT COUNT(*) n, MIN(ts) f, MAX(ts) l FROM futu_night_snapshot WHERE d=?",
            (day,)).fetchone()
        if n and n[0]:
            out["night_bars"] = int(n[0])
            a = conn.execute("SELECT last FROM futu_night_snapshot WHERE d=? ORDER BY ts LIMIT 1",
                             (day,)).fetchone()
            b = conn.execute("SELECT last FROM futu_night_snapshot WHERE d=? ORDER BY ts DESC LIMIT 1",
                             (day,)).fetchone()
            out["night_first"] = float(a[0] or 0) if a else 0.0
            out["night_last"] = float(b[0] or 0) if b else 0.0
    except Exception:  # noqa: BLE001 - night table may not exist on a fresh box
        pass

    try:
        sh = conn.execute(
            "SELECT model, anchor, pred_high, pred_low, pred_close, pred_dir, features "
            "FROM daily_forecast_shadow WHERE d=? AND arm='v2'", (day,)).fetchone()
        if sh:
            f = dict(sh) if not isinstance(sh, dict) else sh
            feats = json.loads(f.get("features") or "{}")
            out.update({
                "has_shadow": True, "shadow_model": f.get("model") or "",
                "shadow_pred_high": float(f.get("pred_high") or 0),
                "shadow_pred_low": float(f.get("pred_low") or 0),
                "shadow_pred_close": float(f.get("pred_close") or 0),
                "shadow_gap_pts": float(feats.get("gap_pts") or 0),
                "shadow_night_bars": int(feats.get("night_bars") or 0),
                "shadow_night_source": feats.get("night_source") or "",
                "shadow_night_last": float(feats.get("night_last") or 0),
            })
    except Exception:  # noqa: BLE001 - shadow table may not exist on a fresh box
        pass

    if out["has_forecast"] and out["has_spot"]:
        s = out["spot"]
        out["in_band"] = out["pred_low"] <= s <= out["pred_high"]
        out["gap_to_band"] = (0.0 if out["in_band"]
                              else (s - out["pred_high"] if s > out["pred_high"]
                                    else s - out["pred_low"]))
        out["vs_pred_close"] = s - out["pred_close"]
        out["shadow_in_band"] = (out["has_shadow"]
                                 and out["shadow_pred_low"] <= s <= out["shadow_pred_high"])
    return out


def _fmt(v: float) -> str:
    return f"{v:,.2f}"


def render_index_check() -> Dict[str, Any]:
    """Public section: a plain-number forecast vs actual comparison."""
    st.markdown(f"**{t('ix_title')}**")
    try:
        conn = daily_forecast.connect()
        s = state(conn)
        conn.close()
    except Exception as exc:
        st.caption(f"{t('ix_empty')} ({exc})")
        return {}
    if not s.get("has_forecast") or not s.get("has_spot"):
        st.caption(t("ix_empty"))
        return s

    c1, c2, c3, c4 = st.columns(4)
    c1.metric(t("ix_pred_range"), f"{s['pred_low']:,.0f} – {s['pred_high']:,.0f}",
              t(f"ix_dir_{s['pred_dir']}") if s["pred_dir"] else "")
    c2.metric(t("ix_pred_close"), _fmt(s["pred_close"]))
    c3.metric(t("ix_spot"), _fmt(s["spot"]), f"{s['vs_pred_close']:+,.2f}")
    c4.metric(t("ix_gap_to_band"),
              t("ix_in_band") if s["in_band"] else f"{s['gap_to_band']:+,.2f}",
              t("ix_hit_yes") if s["in_band"] else t("ix_hit_no"))

    st.caption(t("ix_detail", d=s["d"], hi=f"{s['actual_high']:,.2f}",
                 lo=f"{s['actual_low']:,.2f}", ts=s["last_ts"][-4:] or "—",
                 bars=s["bars"], model=s["model"], captured=s["captured_at"][:16].replace("T", " ")))
    if s.get("has_shadow"):
        if s["shadow_night_bars"]:
            st.caption(t("ix_shadow", model=s["shadow_model"],
                         lo=f"{s['shadow_pred_low']:,.0f}", hi=f"{s['shadow_pred_high']:,.0f}",
                         close=f"{s['shadow_pred_close']:,.0f}",
                         gap=f"{s['shadow_gap_pts']:+.0f}", bars=s["shadow_night_bars"],
                         last=f"{s['shadow_night_last']:,.0f}",
                         hit=t("ix_shadow_hit_yes") if s["shadow_in_band"]
                         else t("ix_shadow_hit_no")))
        else:
            st.caption(t("ix_shadow_no_night", model=s["shadow_model"],
                         lo=f"{s['shadow_pred_low']:,.0f}", hi=f"{s['shadow_pred_high']:,.0f}"))
    if s["night_bars"]:
        st.caption(t("ix_night", bars=s["night_bars"], first=f"{s['night_first']:,.0f}",
                     last=f"{s['night_last']:,.0f}"))
    if s.get("has_forecast") and s.get("has_spot") and s["actual_high"] > 0 and s["actual_low"] > 0:
        st.caption(t("ix_err", hi=f"{s['actual_high'] - s['pred_high']:+,.0f}",
                     lo=f"{s['actual_low'] - s['pred_low']:+,.0f}"))
    st.caption(t("ix_caption"))
    return s
