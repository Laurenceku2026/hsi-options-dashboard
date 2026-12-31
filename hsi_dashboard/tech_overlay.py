"""Friend-style intraday technical overlay for HSI futures (5-minute bars).

PURE PRESENTATION LAYER.  It only READS ``research_bar_5m`` (backfilled 5-min
OHLCV, including the 22:30-03:00 T+1 night session) and ``daily_forecast_log``
(the already-published v1 forecast).  It never writes to a table, never
recomputes a forecast number and never mixes futures prices into the spot /
option-chain pipeline.

The reference screenshot is a charting app's ``Hang Seng Index Futures · 5``
view: candlesticks, several moving averages, Fibonacci retracements, a volume
profile on the right, coloured price tags and a volume histogram at the bottom.
This module reproduces that layout with our own data and adds the one thing the
reference cannot show: the pre-open forecast band, so "Follow my forecast
today" can actually be checked against the path.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from . import flow_snapshot, hkex_daily
from .i18n import t
from .ui_typography import apply_plotly_layout_defaults

FUTURES_CODE = flow_snapshot.NIGHT_FUTURES_CODE  # HK.HSImain (continuous main)
SPOT_CODE = "HK.800000"
MA_WINDOWS: Sequence[int] = (5, 10, 20, 60)
MA_COLORS = ("#f2b705", "#f28c28", "#e0533d", "#8a4fd8")
FIB_RATIOS: Sequence[float] = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)
FIB_COLORS = ("#5b8def", "#e0533d", "#f2a007", "#3f9c5a", "#2aa39a", "#3aa6c8", "#8c7ae6")
UP_COLOR = "#d64545"      # CN convention: rising = red
DOWN_COLOR = "#1f9d6b"    # falling = green
BAND_COLOR = "#6f8fd8"

_COLUMNS = ["ts", "open", "high", "low", "close", "volume", "session", "label"]


# ---------------------------------------------------------------------------
# Data access (read only)
# ---------------------------------------------------------------------------
def _dt(ts: str) -> datetime:
    """'YYYYMMDDHHMM' -> HKT datetime."""
    s = str(ts)
    return datetime(int(s[:4]), int(s[4:6]), int(s[6:8]),
                    int(s[8:10]), int(s[10:12]), tzinfo=ZoneInfo("Asia/Hong_Kong"))


def _label(ts: str) -> str:
    s = str(ts)
    return f"{s[4:6]}/{s[6:8]} {s[8:10]}:{s[10:12]}"


def _rows(conn, sql: str, args=()) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _next_weekday(day: date) -> str:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day.strftime("%Y%m%d")


def _session_of(dt: datetime):
    """``(trading_day, session)`` for one 5-min HSI futures bar.

    HKEX futures trade a day session (about 09:00-16:30) and a T+1 evening
    session (about 17:00-03:00).  Evening bars belong to the NEXT trading day,
    small-hour bars belong to the trading day already in progress; Friday
    evening rolls to Monday.  This keeps one trading day's path continuous
    from the previous evening through the day close, which is the "day range
    starts in the night session" convention the reference chart uses.
    """
    h = dt.hour
    if h >= 17:
        return _next_weekday(dt.date() + timedelta(days=1)), "night"
    if h <= 4:
        return _next_weekday(dt.date()), "night"
    if 8 <= h <= 16:
        return _next_weekday(dt.date()), "day"
    return "", ""


def session_days(conn, code: str = FUTURES_CODE, limit: int = 20,
                 min_bars: int = 60) -> List[str]:
    """Trading days with enough 5-min bars to draw a complete session."""
    try:
        rows = _rows(conn, "SELECT ts FROM research_bar_5m WHERE code=? ORDER BY ts", (code,))
    except Exception:  # noqa: BLE001 - research table may not exist yet
        return []
    counts: Dict[str, int] = {}
    for r in rows:
        try:
            d, session = _session_of(_dt(r["ts"]))
        except (ValueError, IndexError):
            continue
        if d and session:
            counts[d] = counts.get(d, 0) + 1
    good = [d for d, n in counts.items() if n >= int(min_bars)]
    return sorted(good, reverse=True)[:int(limit)]


def session_bars(conn, d: str, code: str = FUTURES_CODE,
                 include_night: bool = True) -> pd.DataFrame:
    """Bars of trading day ``d`` ordered from the 22:30 night session onward.

    Night futures and the day session stay in ONE ordered frame (they are the
    same instrument / continuous main), but every bar carries ``session`` so
    the chart can shade and label them separately.  The spot index and option
    chain tables are never touched.
    """
    try:
        # A trading day's evening bars come from the previous calendar evening
        # (Friday evening -> Monday after a weekend / holiday), so a 7-day
        # look-back is enough and keeps the query small on every page refresh.
        from_day = datetime.strptime(str(d), "%Y%m%d").date() - timedelta(days=7)
        lo, hi = from_day.strftime("%Y%m%d") + "0000", str(d) + "2359"
        rows = _rows(conn,
                     "SELECT ts, open, high, low, close, volume "
                     "FROM research_bar_5m WHERE code=? AND ts BETWEEN ? AND ? ORDER BY ts",
                     (code, lo, hi))
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=_COLUMNS)
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            dt = _dt(r["ts"])
        except (ValueError, IndexError):
            continue
        owner, session = _session_of(dt)
        if not owner or owner != str(d):
            continue
        if session == "night" and not include_night:
            continue
        close = float(r.get("close") or 0)
        if close <= 0:
            continue
        out.append({"ts": str(r["ts"]),
                    "open": float(r.get("open") or close),
                    "high": float(r.get("high") or close),
                    "low": float(r.get("low") or close),
                    "close": close,
                    "volume": float(r.get("volume") or 0),
                    "session": session,
                    "label": _label(r["ts"])})
    return pd.DataFrame(out, columns=_COLUMNS)


def forecast_band(conn, d: str) -> Dict[str, Any]:
    """The pre-open forecast already stored in ``daily_forecast_log`` (read only)."""
    out = {"available": False, "anchor": 0.0, "pred_high": 0.0, "pred_low": 0.0,
           "pred_dir": "", "actual_high": 0.0, "actual_low": 0.0,
           "actual_close": 0.0, "settled": False, "dir_hit": None, "range_hit": None}
    try:
        row = conn.execute(
            "SELECT anchor, pred_high, pred_low, pred_dir, actual_high, actual_low, "
            "actual_close, dir_hit, range_hit, settled_at "
            "FROM daily_forecast_log WHERE d=?", (str(d),)).fetchone()
    except Exception:  # noqa: BLE001
        return out
    if not row:
        return out
    keys = ("anchor", "pred_high", "pred_low", "pred_dir", "actual_high",
            "actual_low", "actual_close", "dir_hit", "range_hit", "settled_at")
    r = dict(zip(keys, row))
    for k in ("anchor", "pred_high", "pred_low", "actual_high", "actual_low", "actual_close"):
        try:
            out[k] = float(r.get(k) or 0)
        except (TypeError, ValueError):
            out[k] = 0.0
    out["pred_dir"] = str(r.get("pred_dir") or "")
    out["dir_hit"] = r.get("dir_hit")
    out["range_hit"] = r.get("range_hit")
    out["settled"] = bool(r.get("settled_at"))
    out["available"] = out["pred_high"] > 0 and out["pred_low"] > 0
    return out


# ---------------------------------------------------------------------------
# Indicators (pure functions, deterministic, no look-ahead claims)
# ---------------------------------------------------------------------------
def moving_averages(df: pd.DataFrame,
                    windows: Sequence[int] = MA_WINDOWS) -> Dict[int, List[float]]:
    close = pd.to_numeric(df.get("close", pd.Series(dtype=float)), errors="coerce")
    return {int(w): close.rolling(int(w), min_periods=1).mean().tolist()
            for w in windows}


def fibonacci_levels(df: pd.DataFrame,
                     ratios: Sequence[float] = FIB_RATIOS) -> List[Dict[str, Any]]:
    """Retracements from the observed session high down to the observed low.

    ``price = high - ratio * (high - low)`` so ratio 0 = high, 1 = low, exactly
    like the reference chart (0.236 near the top, 1.0 at the low).  This is a
    DESCRIPTIVE drawing of bars that already happened, NOT a forecast.
    """
    if df is None or df.empty:
        return []
    hi = float(pd.to_numeric(df["high"], errors="coerce").max())
    lo = float(pd.to_numeric(df["low"], errors="coerce").min())
    if not np.isfinite(hi) or not np.isfinite(lo) or hi <= lo:
        return []
    return [{"ratio": float(r), "price": hi - float(r) * (hi - lo)}
            for r in ratios]


def volume_profile(df: pd.DataFrame, bins: int = 24) -> pd.DataFrame:
    """Volume-by-price histogram (right-hand ladder in the reference chart).

    Each bar's volume is assigned to the price bin of its typical price
    (H+L+C)/3.  Descriptive only; no volume is invented.
    """
    empty = pd.DataFrame(columns=["price", "volume"])
    if df is None or df.empty:
        return empty
    lo = float(pd.to_numeric(df["low"], errors="coerce").min())
    hi = float(pd.to_numeric(df["high"], errors="coerce").max())
    vol = pd.to_numeric(df.get("volume", pd.Series(dtype=float)), errors="coerce").fillna(0.0)
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return empty
    n = max(4, int(bins))
    edges = np.linspace(lo, hi, n + 1)
    acc = np.zeros(n)
    for r in df.itertuples():
        v = float(getattr(r, "volume", 0) or 0)
        if v <= 0:
            continue
        typical = (float(r.high) + float(r.low) + float(r.close)) / 3.0
        idx = int(np.clip(np.searchsorted(edges, typical, side="right") - 1, 0, n - 1))
        acc[idx] += v
    return pd.DataFrame({"price": (edges[:-1] + edges[1:]) / 2.0, "volume": acc})


def band_cover(actual_lo: float, actual_hi: float,
               pred_lo: float, pred_hi: float) -> float:
    """Fraction of the ACTUAL session range covered by the forecast band.

    Same denominator as ``daily_forecast.settle`` (the realised hi-lo span), so
    the displayed overlap and the settled ``range_hit`` flag can never point in
    opposite directions.  Dividing by the *forecast* band width instead would
    answer a different question ("was the band inside the session?") and made
    a 100% overlap sit next to a "miss" on the same row of metrics.
    """
    span = max(float(actual_hi) - float(actual_lo), 1e-9)
    overlap = max(0.0, min(float(actual_hi), float(pred_hi))
                  - max(float(actual_lo), float(pred_lo)))
    return min(1.0, max(0.0, overlap / span))


def overlay_csv(df: pd.DataFrame, mas: Dict[int, List[float]],
                band: Dict[str, Any]) -> str:
    out = df.copy()
    for w, vals in mas.items():
        out[f"sma{w}"] = vals
    if band.get("available"):
        out["pred_high"] = band["pred_high"]
        out["pred_low"] = band["pred_low"]
        out["anchor"] = band["anchor"]
    return "\ufeff" + out.to_csv(index=False)


# ---------------------------------------------------------------------------
# Chart
# ---------------------------------------------------------------------------
def overlay_chart(df: pd.DataFrame, *, d: str = "",
                  mas: Optional[Dict[int, List[float]]] = None,
                  fib: Optional[List[Dict[str, Any]]] = None,
                  profile: Optional[pd.DataFrame] = None,
                  band: Optional[Dict[str, Any]] = None,
                  show_ma: bool = True, show_fib: bool = True,
                  show_band: bool = True) -> go.Figure:
    """Candles + MAs + Fib + forecast band + volume profile + volume histogram."""
    fig = make_subplots(
        rows=2, cols=2, column_widths=[0.82, 0.18], row_heights=[0.82, 0.18],
        shared_yaxes=True, horizontal_spacing=0.015, vertical_spacing=0.035,
    )
    if df is None or df.empty:
        return fig

    mas = mas if mas is not None else moving_averages(df)
    fib = fib if fib is not None else fibonacci_levels(df)
    profile = profile if profile is not None else volume_profile(df)
    band = band or {}
    x = list(range(len(df)))
    close = pd.to_numeric(df["close"], errors="coerce")

    fig.add_trace(go.Candlestick(
        x=x, open=df["open"], high=df["high"], low=df["low"], close=close,
        name=t("ov_candle"),
        increasing=dict(line=dict(color=UP_COLOR, width=1), fillcolor=UP_COLOR),
        decreasing=dict(line=dict(color=DOWN_COLOR, width=1), fillcolor=DOWN_COLOR),
        hovertemplate="%{x}<br>O %{open:,.0f} H %{high:,.0f}<br>L %{low:,.0f} C %{close:,.0f}<extra></extra>",
    ), row=1, col=1)

    if show_ma:
        for i, (w, vals) in enumerate(mas.items()):
            fig.add_trace(go.Scatter(x=x, y=vals, mode="lines",
                                     name=f"SMA{int(w)}",
                                     line=dict(color=MA_COLORS[i % len(MA_COLORS)], width=1.8),
                                     hovertemplate="%{y:,.0f}<extra>SMA" + str(int(w)) + "</extra>"),
                          row=1, col=1)

    if show_fib:
        for i, lv in enumerate(fib):
            ratio, price = lv["ratio"], lv["price"]
            fig.add_hline(y=price, row=1, col=1,
                          line=dict(color=FIB_COLORS[i % len(FIB_COLORS)], width=1, dash="dot"),
                          annotation_text=(f"{ratio:g} ({price:,.0f})" if ratio > 0 else ""),
                          annotation_position="top left",
                          annotation_font=dict(size=10, color=FIB_COLORS[i % len(FIB_COLORS)]))

    # The published pre-open forecast: a band, an anchor and two boundary lines.
    if show_band and band.get("available"):
        hi, lo = float(band["pred_high"]), float(band["pred_low"])
        fig.add_hrect(y0=lo, y1=hi, row=1, col=1,
                      fillcolor=BAND_COLOR, opacity=0.12, line_width=0,
                      annotation_text=t("ov_band_label"), annotation_position="top left",
                      annotation_font=dict(size=11, color="#415a9c"))
        for val, key, dash in ((hi, "ov_pred_high", "dash"),
                               (lo, "ov_pred_low", "dash"),
                               (float(band.get("anchor") or 0), "ov_anchor", "dot")):
            if val > 0:
                fig.add_hline(y=val, row=1, col=1,
                              line=dict(color=("#415a9c" if dash == "dash" else "#8a94a6"),
                                        width=1.4, dash=dash),
                              annotation_text=f"{t(key)} {val:,.0f}",
                              annotation_position="bottom right",
                              annotation_font=dict(size=10))

    # Night / day split: the friend's "daily range starts at 22:30".
    night_n = int((df["session"] == "night").sum())
    if 0 < night_n < len(df):
        fig.add_vline(x=night_n - 0.5, row=1, col=1,
                      line=dict(color="#9aa3b2", width=1, dash="dot"),
                      annotation_text=t("ov_day_open"), annotation_position="top right",
                      annotation_font=dict(size=10))
        fig.add_vrect(x0=-0.5, x1=night_n - 0.5, row=1, col=1,
                      fillcolor="#8f7ad6", opacity=0.06, line_width=0)

    # Bottom volume histogram.
    colors = [UP_COLOR if float(c) >= float(o) else DOWN_COLOR
              for c, o in zip(df["close"], df["open"])]
    fig.add_trace(go.Bar(x=x, y=df["volume"], marker_color=colors,
                         name=t("ov_volume"), opacity=0.65,
                         hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"),
                  row=2, col=1)

    # Right-hand volume-by-price ladder, sharing the main price axis.
    if profile is not None and not profile.empty:
        lo = float(pd.to_numeric(df["low"], errors="coerce").min())
        hi = float(pd.to_numeric(df["high"], errors="coerce").max())
        width = (hi - lo) / max(1, len(profile)) * 0.9
        anchor = float(band.get("anchor") or 0) or float(close.iloc[-1])
        fig.add_trace(go.Bar(
            x=profile["volume"], y=profile["price"], orientation="h",
            width=width, name=t("ov_profile"),
            marker_color=["#2f80ed" if float(p) >= anchor else "#8b94a3"
                          for p in profile["price"]],
            hovertemplate="%{y:,.0f}<br>%{x:,.0f}<extra></extra>"),
            row=1, col=2)

    labels = [str(v) for v in df["label"]]
    step = max(1, len(x) // 10)
    ticks = x[::step]
    fig.update_xaxes(type="linear", tickmode="array", tickvals=ticks,
                     ticktext=[labels[i] for i in ticks], tickangle=-40,
                     showgrid=False, row=1, col=1)
    fig.update_xaxes(matches="x", showticklabels=False, showgrid=False, row=2, col=1)
    fig.update_xaxes(showticklabels=False, showgrid=False, row=1, col=2)
    fig.update_yaxes(tickformat=",.0f", showgrid=True, gridcolor="#eef0f4",
                     title_text=t("ov_axis_point"), row=1, col=1)
    fig.update_yaxes(showticklabels=False, showgrid=False, row=2, col=1)

    # Coloured price tags on the right, like the reference app.
    tags: List[tuple] = []
    if band.get("available"):
        tags += [(float(band["pred_high"]), "#2f80ed", t("ov_pred_high")),
                 (float(band["anchor"] or 0), "#8a94a6", t("ov_anchor")),
                 (float(band["pred_low"]), "#8a4fd8", t("ov_pred_low"))]
    tags.append((float(close.iloc[-1]), "#159c8c", t("ov_last")))
    for price, color, name in tags:
        if price <= 0:
            continue
        fig.add_annotation(xref="paper", yref="y", x=1.0, y=price,
                           xanchor="left", text=f"{name} {price:,.0f}",
                           showarrow=False, bgcolor=color, borderpad=3,
                           font=dict(color="white", size=10))

    apply_plotly_layout_defaults(
        fig, height=560,
        # Pin the title to the top of the figure container (not the vertical
        # centre of the top margin), so it sits under the toggles and leaves a
        # clear gap above the legend / plotting area.
        title=dict(text=t("ov_chart_title", d=d, code=FUTURES_CODE),
                   x=0.0, xanchor="left", xref="container",
                   y=0.98, yanchor="top", yref="container"),
        margin=dict(l=52, r=118, t=96, b=62),
        barmode="overlay", showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.055, x=0,
                    font=dict(size=10)),
        xaxis_rangeslider_visible=False,
    )
    return fig


# ---------------------------------------------------------------------------
# Streamlit section
# ---------------------------------------------------------------------------
def render_overlay_section() -> None:
    """Public section: friend-style intraday chart + forecast verification."""
    st.markdown(f"**{t('ov_title')}**")
    try:
        conn = hkex_daily.connect()   # read only: research tables already exist
        days = session_days(conn, limit=20)
        if not days:
            st.caption(t("ov_empty"))
            conn.close()
            return
        d = st.selectbox(t("ov_day"), days, key="tech_overlay_day")
        df = session_bars(conn, d)
        band = forecast_band(conn, d)
        conn.close()
    except Exception as exc:  # noqa: BLE001
        st.caption(f"{t('ov_empty')} ({exc})")
        return
    if df.empty or len(df) < 5:
        st.caption(t("ov_empty"))
        return

    mas = moving_averages(df)
    fib = fibonacci_levels(df)
    profile = volume_profile(df)
    c1, c2 = st.columns(2)
    with c1:
        show_ma = st.checkbox(t("ov_show_ma"), value=True, key="ov_ma")
        show_fib = st.checkbox(t("ov_show_fib"), value=True, key="ov_fib")
    with c2:
        show_band = st.checkbox(t("ov_show_band"), value=True, key="ov_band",
                                disabled=not band.get("available"))

    st.plotly_chart(overlay_chart(df, d=d, mas=mas, fib=fib, profile=profile,
                                  band=band, show_ma=show_ma, show_fib=show_fib,
                                  show_band=show_band),
                    use_container_width=True)

    hi = float(pd.to_numeric(df["high"], errors="coerce").max())
    lo = float(pd.to_numeric(df["low"], errors="coerce").min())
    cols = st.columns(4)
    cols[0].metric(t("ov_high_low"), f"{lo:,.0f} – {hi:,.0f}")
    cols[1].metric(t("ov_bars"), f"{len(df):,}",
                   f"{int((df['session'] == 'night').sum())} {t('ov_night_bars')}")
    if band.get("available"):
        ph, pl = float(band["pred_high"]), float(band["pred_low"])
        covered = band_cover(lo, hi, pl, ph)
        cols[2].metric(t("ov_pred_range"), f"{pl:,.0f} – {ph:,.0f}")
        cols[3].metric(t("ov_range_overlap"), f"{covered:.0%}",
                       (t("ov_hit_yes") if band.get("range_hit") else t("ov_hit_no"))
                       if band.get("settled") else "")
    else:
        cols[2].metric(t("ov_pred_range"), "—")
        cols[3].caption(t("ov_no_forecast"))

    st.download_button(t("ov_csv"), data=overlay_csv(df, mas, band),
                       file_name=f"hsi_tech_overlay_{d}.csv", mime="text/csv")
    st.caption(t("ov_caption", code=FUTURES_CODE))
    st.caption(t("ov_disclaimer"))
