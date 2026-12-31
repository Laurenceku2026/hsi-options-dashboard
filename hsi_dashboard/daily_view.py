"""Presentation layer for the friend's feedback: totals, daily graph,
forecast path and 時辰 observation import. Pure math lives in
``daily_forecast`` / ``ziwei_observations`` / ``turnover_flow``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from . import daily_forecast, flow_snapshot, ziwei_attributes, ziwei_observations
from .i18n import palace_full, t
from .turnover_flow import build_flow_frame, flow_totals
from .ui_typography import apply_plotly_layout_defaults


def _num(df: pd.DataFrame, col: str) -> float:
    if col not in df.columns:
        return 0.0
    return float(pd.to_numeric(df[col], errors="coerce").fillna(0.0).sum())


def totals(processed: List[pd.DataFrame], buy_ratio: float,
           value_col: str = "turnover") -> Dict[str, float]:
    """Sum across ALL monthly boards (2612 -> 2703), not just the front month."""
    turnover = volume = premium = oi = 0.0
    contracts = 0
    bull = bear = 0.0
    for df in processed:
        turnover += _num(df, "turnover")
        volume += _num(df, "volume")
        oi += _num(df, "open_interest")
        if "last_price" in df.columns and "volume" in df.columns:
            premium += float((pd.to_numeric(df["last_price"], errors="coerce").fillna(0.0)
                              * pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)).sum())
        contracts += len(df)
        try:
            ft = flow_totals(build_flow_frame(df, buy_ratio, value_col=value_col))
            bull += ft["bullish"]
            bear += ft["bearish"]
        except Exception:
            pass
    return {"turnover": turnover, "volume": volume, "premium": premium, "oi": oi,
            "contracts": contracts, "bullish": bull, "bearish": bear, "net": bull - bear}


def render_totals_section(processed: List[pd.DataFrame], buy_ratio: float,
                          value_col: str = "turnover") -> None:
    v = totals(processed, buy_ratio, value_col)
    st.markdown(f"**{t('totals_title')}**")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(t("totals_turnover"), f"{v['turnover']:,.0f}")
    c2.metric(t("totals_volume"), f"{v['volume']:,.0f}")
    c3.metric(t("totals_premium"), f"{v['premium']:,.0f}")
    c4.metric(t("totals_net"), f"{v['net']:+,.0f}")
    c5.metric(t("totals_contracts"), f"{int(v['contracts']):,}")
    st.caption(t("totals_caption"))


def _abx_daily_frame(conn) -> pd.DataFrame:
    return pd.DataFrame([dict(r) for r in conn.execute(
        """
        SELECT d, SUM(a_turnover) a, SUM(b_turnover) b, SUM(x_turnover) x,
               SUM(tick_sample) ticks, COUNT(*) n
        FROM abx_daily_snapshot GROUP BY d ORDER BY d
        """).fetchall()])


def render_daily_trend() -> None:
    """Daily table -> graph (PDF Pt 2): A/B/X flow history as lines."""
    st.markdown(f"**{t('daily_trend_title')}**")
    try:
        conn = daily_forecast.connect()
        df = _abx_daily_frame(conn)
        conn.close()
    except Exception as exc:
        st.caption(f"{t('daily_trend_empty')} ({exc})")
        return
    if df.empty:
        st.caption(t("daily_trend_empty"))
        return
    total = df["a"] + df["b"] + df["x"]
    df["a_pct"] = np.where(total > 0, df["a"] / total * 100, 0)
    df["b_pct"] = np.where(total > 0, df["b"] / total * 100, 0)
    df["net"] = df["a"] - df["b"]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df["d"], y=df["a_pct"], name="A", mode="lines+markers"))
    fig.add_trace(go.Scatter(x=df["d"], y=df["b_pct"], name="B", mode="lines+markers"))
    fig.add_trace(go.Bar(x=df["d"], y=df["net"], name=t("daily_trend_net"), opacity=0.35))
    apply_plotly_layout_defaults(fig, height=340, title=t("daily_trend_title"))
    fig.update_yaxes(title_text="% / " + t("daily_trend_net"))
    st.plotly_chart(fig, use_container_width=True)
    st.caption(t("daily_trend_caption"))


def forecast_chart(frame: pd.DataFrame) -> go.Figure:
    """Predicted high/low band + predicted/actual close path."""
    fig = go.Figure()
    if frame is None or frame.empty:
        return fig
    d = frame["d"].tolist()
    hi = pd.to_numeric(frame["pred_high"], errors="coerce")
    lo = pd.to_numeric(frame["pred_low"], errors="coerce")
    fig.add_trace(go.Scatter(x=d, y=hi, name=t("forecast_band"), line=dict(width=0),
                             showlegend=False, hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=d, y=lo, name=t("forecast_band"),
                             fill="tonexty", fillcolor="rgba(31,110,235,0.14)",
                             line=dict(width=0), hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=d, y=pd.to_numeric(frame["pred_close"], errors="coerce"),
                             name=t("forecast_pred_close"), mode="lines+markers",
                             line=dict(dash="dash")))
    if "actual_close" in frame.columns:
        act = pd.to_numeric(frame["actual_close"], errors="coerce")
        if act.notna().any():
            fig.add_trace(go.Scatter(x=d, y=act, name=t("forecast_actual_close"), mode="lines+markers"))
    apply_plotly_layout_defaults(fig, height=400, title=t("forecast_chart_title"))
    fig.update_yaxes(tickformat=",.0f")
    fig.update_xaxes(tickangle=-35)
    return fig


def _settlement_frame(fc: pd.DataFrame, conn=None) -> pd.DataFrame:
    """One row per PUBLISHED forecast, settled or not, so gaps are visible."""
    cols = ("d", "pred_dir", "pred_low", "pred_high", "pred_close",
            "actual_close", "dir_hit", "range_cover", "close_err", "settled_at")
    if fc is None or fc.empty:
        return pd.DataFrame()
    df = fc[[c for c in cols if c in fc.columns]].copy()
    for c in ("pred_low", "pred_high", "pred_close", "actual_close", "range_cover", "close_err"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").round(4)
    df = df.rename(columns={c: t(f"fc_col_{c}") for c in cols if c in df.columns})
    if conn is not None and t("fc_col_d") in df.columns:
        try:
            cal = {str(r[0]): int(r[1]) for r in conn.execute(
                "SELECT d, is_trading FROM trading_calendar").fetchall()}
            df[t("fc_col_trading")] = df[t("fc_col_d")].map(
                lambda d: "✓" if cal.get(str(d), 1) else "—")
        except Exception:  # noqa: BLE001
            pass
    return df


def render_forecast_section() -> None:
    st.markdown(f"**{t('forecast_title')}**")
    detail = pd.DataFrame()
    try:
        conn = daily_forecast.connect()
        pending = daily_forecast.pending_settlements(conn)
        for day in pending:
            daily_forecast.settle(conn, day)
        ev = daily_forecast.evaluate(conn)
        fc = daily_forecast.frame(conn, 60)
        detail = _settlement_frame(fc, conn)
        conn.close()
    except Exception as exc:
        st.caption(f"{t('forecast_empty')} ({exc})")
        return
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(t("forecast_samples"), int(ev["samples"]))
    c2.metric(t("forecast_dir_hit"), "—" if ev["dir_hit_rate"] is None else f"{ev['dir_hit_rate']:.0%}")
    c3.metric(t("forecast_range_cover"), "—" if ev["avg_range_cover"] is None else f"{ev['avg_range_cover']:.0%}")
    c4.metric(t("forecast_mae"), "—" if ev["mae_close"] is None else f"{ev['mae_close']:.2%}")
    if fc.empty:
        st.caption(t("forecast_empty"))
        return
    last = fc.iloc[-1]
    st.caption(t("forecast_latest", d=str(last["d"]), dir=str(last["pred_dir"]),
                 hi=f"{float(last['pred_high']):,.0f}", lo=f"{float(last['pred_low']):,.0f}",
                 close=f"{float(last['pred_close']):,.0f}"))
    st.caption(t("forecast_accuracy_note", n=int(ev["samples"])))
    if not detail.empty:
        st.markdown(f"**{t('forecast_detail_title')}**")
        st.dataframe(detail, use_container_width=True, height=300)
    st.caption(t("forecast_chart_merged"))
    st.caption(t("forecast_caption"))


def _bracket_labels(values: pd.Series, every: int = 1) -> List[str]:
    """Hand-drawing style '(21956)' labels; ``every`` thins dense intraday bars."""
    out: List[str] = []
    for i, v in enumerate(values.tolist()):
        if pd.isna(v):
            out.append("")
        elif every > 1 and i % every != 0 and i != len(values) - 1:
            out.append("")
        else:
            out.append(f"({float(v):,.0f})")
    return out


def daily_path_chart(frame: pd.DataFrame) -> go.Figure:
    """The friend's hand-drawn daily point path, generated from stored forecasts.

    A centre line with bracketed point labels, a shaded high/low band, the
    actual close path and a horizontal previous-close baseline. No LLM and no
    human drawing: every number comes from ``daily_forecast_log``.
    """
    fig = go.Figure()
    if frame is None or frame.empty:
        return fig
    d = frame["d"].tolist()
    hi = pd.to_numeric(frame["pred_high"], errors="coerce")
    lo = pd.to_numeric(frame["pred_low"], errors="coerce")
    pred = pd.to_numeric(frame["pred_close"], errors="coerce")
    fig.add_trace(go.Scatter(x=d, y=hi, line=dict(width=0), showlegend=False,
                             hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=d, y=lo, name=t("path_band"), fill="tonexty",
                             fillcolor="rgba(31,110,235,0.13)", line=dict(width=0),
                             hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=d, y=pred, name=t("path_pred"), mode="lines+markers+text",
                             text=_bracket_labels(pred), textposition="top center",
                             textfont=dict(size=10), line=dict(color="#1f6eeb", width=2.5)))
    if "actual_close" in frame.columns:
        act = pd.to_numeric(frame["actual_close"], errors="coerce")
        if act.notna().any():
            fig.add_trace(go.Scatter(x=d, y=act, name=t("path_actual"),
                                     mode="lines+markers+text",
                                     text=_bracket_labels(act), textposition="bottom center",
                                     textfont=dict(size=10),
                                     line=dict(color="#d1443f", width=2)))
    if "anchor" in frame.columns:
        base = pd.to_numeric(frame["anchor"], errors="coerce").dropna()
        if not base.empty:
            fig.add_hline(y=float(base.iloc[0]), line=dict(color="#8a94a6", dash="dot", width=1),
                          annotation_text=t("path_base"), annotation_position="top left")
    apply_plotly_layout_defaults(fig, height=420, title=t("path_daily_title"))
    _time_axis(fig, d)
    return fig


def _intraday_frame(conn):
    """Latest trading day's 5-minute spot path, so the graph is never empty.

    The table stores one row PER CONTRACT per bar (thousands per day), so we
    must collapse to one spot value per 5-minute ``ts`` before plotting;
    otherwise every contract becomes a separate point stacked on two x values.
    """
    try:
        day = conn.execute("SELECT MAX(d) FROM futu_intraday_snapshot").fetchone()[0]
        if not day:
            return pd.DataFrame(), ""
        rows = [dict(r) for r in conn.execute(
            "SELECT ts, MAX(spot) AS spot FROM futu_intraday_snapshot "
            "WHERE d=? AND spot>0 GROUP BY ts ORDER BY ts", (day,)).fetchall()]
        return pd.DataFrame(rows), str(day)
    except Exception:
        return pd.DataFrame(), ""


def overnight_gap(conn, day: str = "") -> Dict[str, Any]:
    """Overnight gap proxy + T+1 night-futures coverage for one trading day.

    The 09:25 spot bar is the first observable price AFTER the night session,
    so ``first_bar - previous day close`` measures the gap our pre-open
    forecast (anchored on T-1 day-session close) does not see.  Night futures
    bars are stored separately and NEVER mixed into the spot path.
    """
    out = {"available": False, "day": "", "first_ts": "", "open_spot": 0.0,
           "prev_close": 0.0, "gap_pts": 0.0, "gap_pct": 0.0,
           "night_bars": 0, "night_first": 0.0, "night_last": 0.0,
           "night_change_pts": 0.0}
    try:
        d = day or conn.execute("SELECT MAX(d) FROM futu_intraday_snapshot").fetchone()[0]
        if not d:
            return out
        out["day"] = str(d)
        first = conn.execute(
            "SELECT ts, MAX(spot) sp FROM futu_intraday_snapshot "
            "WHERE d=? AND spot>0 GROUP BY ts ORDER BY ts LIMIT 1", (d,)).fetchone()
        prev = conn.execute(
            "SELECT d FROM futu_intraday_snapshot WHERE d < ? "
            "GROUP BY d ORDER BY d DESC LIMIT 1", (d,)).fetchone()
        if first and prev:
            prevc = conn.execute(
                "SELECT spot FROM futu_intraday_snapshot WHERE d=? AND spot>0 "
                "ORDER BY ts DESC LIMIT 1", (prev[0],)).fetchone()
            if prevc and first[1] and prevc[0]:
                out["first_ts"] = str(first[0])
                out["open_spot"] = float(first[1])
                out["prev_close"] = float(prevc[0])
                out["gap_pts"] = out["open_spot"] - out["prev_close"]
                out["gap_pct"] = out["gap_pts"] / out["prev_close"]
                out["available"] = True
        try:
            n = conn.execute(
                "SELECT COUNT(*) n, MIN(ts) f, MAX(ts) l FROM futu_night_snapshot WHERE d=?",
                (d,)).fetchone()
            out["night_bars"] = int(n[0] or 0)
            if out["night_bars"]:
                a = conn.execute("SELECT last FROM futu_night_snapshot WHERE d=? ORDER BY ts LIMIT 1",
                                 (d,)).fetchone()
                b = conn.execute("SELECT last FROM futu_night_snapshot WHERE d=? ORDER BY ts DESC LIMIT 1",
                                 (d,)).fetchone()
                out["night_first"] = float(a[0] or 0)
                out["night_last"] = float(b[0] or 0)
                out["night_change_pts"] = out["night_last"] - out["night_first"]
        except Exception:  # noqa: BLE001 - night table may not exist yet
            pass
        return out
    except Exception:  # noqa: BLE001
        return out


def _clock_labels(ts_values) -> List[str]:
    """YYYYMMDDHHMM -> HH:MM, so Plotly uses an evenly spaced category axis."""
    out: List[str] = []
    for v in ts_values:
        s = "".join(ch for ch in str(v) if ch.isdigit())
        out.append(f"{s[-4:-2]}:{s[-2:]}" if len(s) >= 4 and s[-4:].isdigit() else str(v))
    return out


def _time_axis(fig, labels: List[str], *, max_ticks: int = 12) -> None:
    """Sparse time ticks + explicit axis titles; keeps the chart readable."""
    step = max(1, len(labels) // max_ticks)
    ticks = labels[::step]
    fig.update_xaxes(
        type="category", categoryorder="array", categoryarray=labels,
        tickmode="array", tickvals=ticks, ticktext=ticks, tickangle=-40,
        title_text=t("path_axis_time"),
    )
    fig.update_yaxes(title_text=t("path_axis_point"), tickformat=",.0f")


def intraday_path_chart(frame: pd.DataFrame, day: str = "") -> go.Figure:
    """5-minute spot path for one trading day, with bracketed point labels."""
    fig = go.Figure()
    if frame is None or frame.empty or len(frame) < 2:
        return fig
    x = _clock_labels(frame["ts"])
    y = pd.to_numeric(frame["spot"], errors="coerce")
    every = max(1, len(y) // 12)
    fig.add_trace(go.Scatter(x=x, y=y, name=t("path_intraday_series"),
                             mode="lines+markers+text", text=_bracket_labels(y, every),
                             textposition="top center", textfont=dict(size=10),
                             line=dict(color="#1f6eeb", width=2.5),
                             marker=dict(size=5),
                             hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"))
    fig.add_hline(y=float(y.iloc[0]), line=dict(color="#8a94a6", dash="dot", width=1),
                  annotation_text=t("path_base"), annotation_position="top left")
    apply_plotly_layout_defaults(fig, height=380,
                                 title=t("path_intraday_title", d=day))
    _time_axis(fig, x)
    return fig


def render_path_section() -> None:
    """Auto-generated equivalent of the friend's hand-drawn daily graph."""
    st.markdown(f"**{t('path_title')}**")
    frame = pd.DataFrame()
    intra = pd.DataFrame()
    day = ""
    gap = {"available": False}
    try:
        conn = daily_forecast.connect()
        frame = daily_forecast.frame(conn, 60)
        intra, day = _intraday_frame(conn)
        gap = overnight_gap(conn, day)
        conn.close()
    except Exception as exc:
        st.caption(f"{t('path_empty')} ({exc})")
    shown = False
    if not frame.empty:
        st.plotly_chart(daily_path_chart(frame), use_container_width=True)
        st.caption(t("path_actual_note"))
        shown = True
    if not intra.empty and len(intra) >= 2:
        st.plotly_chart(intraday_path_chart(intra, day), use_container_width=True)
        last_bar = _clock_labels([str(intra["ts"].iloc[-1])])[0]
        st.caption(t("path_freshness", bar=last_bar))
        shown = True
    if not shown:
        st.caption(t("path_empty"))
    if gap.get("available"):
        st.caption(t("path_gap_note", open=f"{gap['open_spot']:,.2f}",
                     prev=f"{gap['prev_close']:,.2f}",
                     gap=f"{gap['gap_pts']:+.0f}", pct=f"{gap['gap_pct']:+.2%}"))
    st.caption(t("path_night_note", bars=gap.get("night_bars", 0),
                 first=(f"{gap['night_first']:,.0f}" if gap.get("night_bars") else "—"),
                 last=(f"{gap['night_last']:,.0f}" if gap.get("night_bars") else "—"),
                 chg=(f"{gap['night_change_pts']:+.0f}" if gap.get("night_bars") else "—"),
                 code=flow_snapshot.NIGHT_FUTURES_CODE))
    st.caption(t("path_caption"))


def render_observation_uploader() -> None:
    """Template download for everyone; professional-only recording on the ECS DB."""
    from . import account_ui
    with st.expander(t("obs_title"), expanded=False):
        st.caption(t("obs_caption"))
        st.download_button(t("obs_template"), data=ziwei_observations.template_csv(),
                           file_name="ziwei_observations_template.csv", mime="text/csv")
        if not account_ui.is_pro():
            st.caption(t("obs_pro_only"))
            return
        owner = (st.session_state.get("acct_email") or "").strip().lower()

        # One-row form: 時辰 -> 實際結果, saved directly on the ECS database.
        st.markdown(f"**{t('obs_form_title')}**")
        with st.form("ziwei_obs_form", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            with c1:
                day = st.text_input(t("obs_date"), value=datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d"))
            with c2:
                shichen = st.selectbox(t("obs_shichen"), list(ziwei_observations.SHICHEN))
            with c3:
                outcome = st.selectbox(t("obs_outcome"), list(ziwei_observations.OUTCOMES))
            c4, c5 = st.columns(2)
            with c4:
                metric = st.text_input(t("obs_metric"), value="mom_up")
            with c5:
                value = st.number_input(t("obs_value"), value=0.0, format="%.4f")
            note = st.text_input(t("obs_note"), value="")
            submitted = st.form_submit_button(t("obs_save"), use_container_width=True)
        if submitted:
            try:
                ziwei_observations.add_observation(
                    d=day, shichen=shichen, outcome=outcome, metric=metric,
                    value=value, note=note, owner=owner)
                st.success(t("obs_saved"))
            except Exception as exc:
                st.error(f"{t('obs_import_failed')}: {exc}")

        # Stored records for this account, plus export of what was recorded.
        try:
            conn = ziwei_observations.connect()
            rows = ziwei_observations.list_rows(conn, owner=owner, limit=300)
            conn.close()
        except Exception as exc:
            rows = []
            st.caption(f"{t('obs_list_empty')} ({exc})")
        if rows:
            st.markdown(f"**{t('obs_saved_list')}** ({len(rows)})")
            df = pd.DataFrame(rows)[list(ziwei_observations.CSV_COLUMNS) + ["owner"]]
            st.dataframe(df, use_container_width=True, height=260)
            st.download_button(t("obs_export"), data=ziwei_observations.export_csv(rows),
                               file_name="ziwei_observations.csv", mime="text/csv")
            with st.form("ziwei_obs_delete"):
                keys = [f"{r['d']} · {r['shichen']} · {r['metric']}" for r in rows]
                pick = st.selectbox(t("obs_delete_pick"), keys)
                if st.form_submit_button(t("obs_delete")):
                    r = rows[keys.index(pick)]
                    conn = ziwei_observations.connect()
                    ziwei_observations.delete_row(conn, d=r["d"], shichen=r["shichen"],
                                                 metric=r["metric"], owner=owner)
                    conn.close()
                    st.success(t("obs_deleted"))
                    st.rerun()
        else:
            st.caption(t("obs_list_empty"))

        # Pro-only archive view: does the recorded momentum actually beat the
        # deterministic forecast? Screening output, never a trading rule.
        with st.expander(t("obs_lift_title"), expanded=False):
            try:
                conn = ziwei_observations.connect()
                lift = ziwei_observations.observation_lift(conn, 60, owner=owner)
                conn.close()
            except Exception as exc:  # noqa: BLE001 - DB may be read-only
                lift = {}
                st.caption(f"{t('obs_lift_empty')} ({exc})")
            if lift.get("overlap_days", 0) > 0:
                c1, c2, c3 = st.columns(3)
                c1.metric(t("obs_lift_overlap"), int(lift["overlap_days"]))
                c2.metric(t("obs_lift_baseline"),
                          "—" if lift["forecast_dir_hit"] is None
                          else f"{lift['forecast_dir_hit']:.0%}")
                c3.metric(t("obs_lift_momentum"),
                          "—" if lift["momentum_dir_hit"] is None
                          else f"{lift['momentum_dir_hit']:.0%}")
            else:
                st.caption(t("obs_lift_empty"))
            st.caption(t("obs_lift_note"))

        up = st.file_uploader(t("obs_upload"), type=["csv"], key="ziwei_obs_upload")
        if up is None:
            return
        try:
            parsed = ziwei_observations.parse_csv(up.read().decode("utf-8-sig"))
            n = ziwei_observations.import_rows(parsed, owner=owner)
            st.success(t("obs_imported", n=n))
        except Exception as exc:
            st.error(f"{t('obs_import_failed')}: {exc}")


def attribute_path_chart(path: List[Dict[str, Any]], fc: pd.DataFrame) -> go.Figure:
    """Hand-keyed Zi Wei target points vs the app forecast / settled close."""
    fig = go.Figure()
    if path:
        x = [p["d"] for p in path]
        y = [float(p["target_point"]) for p in path]
        fig.add_trace(go.Scatter(
            x=x, y=y, name=t("attr_path_target"), mode="lines+markers+text",
            text=[f"({v:,.0f})" for v in y], textposition="top center",
            textfont=dict(size=10), line=dict(color="#8a4fd8", width=2.5),
            hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>"))
    if fc is not None and not fc.empty:
        d = fc["d"].tolist()
        pred = pd.to_numeric(fc["pred_close"], errors="coerce")
        fig.add_trace(go.Scatter(x=d, y=pred, name=t("attr_path_pred"),
                                 mode="lines+markers", line=dict(dash="dash")))
        if "actual_close" in fc.columns:
            act = pd.to_numeric(fc["actual_close"], errors="coerce")
            if act.notna().any():
                fig.add_trace(go.Scatter(x=d, y=act, name=t("attr_path_actual"),
                                         mode="lines+markers"))
    apply_plotly_layout_defaults(fig, height=380, title=t("attr_path_title"))
    fig.update_yaxes(title_text=t("path_axis_point"), tickformat=",.0f")
    fig.update_xaxes(tickangle=-35)
    return fig


def render_attribute_uploader() -> None:
    """Pro-only archive for the friend's hand-keyed Zi Wei attributes."""
    from . import account_ui
    with st.expander(t("attr_title"), expanded=False):
        st.caption(t("attr_caption"))
        st.download_button(t("attr_template"), data=ziwei_attributes.template_csv(),
                           file_name="ziwei_attributes_template.csv", mime="text/csv")
        if not account_ui.is_pro():
            st.caption(t("attr_pro_only"))
            return
        owner = (st.session_state.get("acct_email") or "").strip().lower()

        st.markdown(f"**{t('attr_form_title')}**")
        with st.form("ziwei_attr_form", clear_on_submit=True):
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                day = st.text_input(t("attr_date"),
                                    value=datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d"))
            with c2:
                shichen = st.selectbox(t("attr_shichen"), list(ziwei_attributes.SHICHEN))
            with c3:
                palace = st.selectbox(t("attr_palace"), [""] + list(ziwei_attributes.PALACES),
                                      format_func=lambda k: palace_full(k) if k else "—")
            with c4:
                sihua = st.selectbox(t("attr_sihua"), list(ziwei_attributes.SIHUA))
            c5, c6, c7, c8 = st.columns(4)
            with c5:
                star = st.text_input(t("attr_star"), value="")
            with c6:
                target = st.number_input(t("attr_target"), value=0.0, min_value=0.0,
                                         step=100.0, format="%.0f")
            with c7:
                direction = st.selectbox(t("attr_direction"), list(ziwei_attributes.DIRECTIONS))
            with c8:
                name = st.text_input(t("attr_name"), value="流日目標")
            note = st.text_input(t("attr_note"), value="")
            submitted = st.form_submit_button(t("attr_save"), use_container_width=True)
        if submitted:
            try:
                ziwei_attributes.add_attribute(
                    d=day, shichen=shichen, palace=palace, star=star, sihua=sihua,
                    target_point=target, direction=direction, attribute=name,
                    note=note, owner=owner)
                st.success(t("attr_saved"))
            except Exception as exc:
                st.error(f"{t('attr_import_failed')}: {exc}")

        try:
            conn = ziwei_attributes.connect()
            rows = ziwei_attributes.list_rows(conn, owner=owner, limit=500)
            fc = daily_forecast.frame(conn, 120)
            conn.close()
        except Exception as exc:  # noqa: BLE001
            rows, fc = [], pd.DataFrame()
            st.caption(f"{t('attr_list_empty')} ({exc})")

        if rows:
            st.markdown(f"**{t('attr_saved_list')}** ({len(rows)})")
            df = pd.DataFrame(rows)[list(ziwei_attributes.CSV_COLUMNS) + ["owner"]]
            st.dataframe(df, use_container_width=True, height=260)
            st.download_button(t("attr_export"), data=ziwei_attributes.export_csv(rows),
                               file_name="ziwei_attributes.csv", mime="text/csv")
            with st.form("ziwei_attr_delete"):
                keys = [f"{r['d']} · {r['shichen']} · {r['attribute']}" for r in rows]
                pick = st.selectbox(t("attr_delete_pick"), keys)
                if st.form_submit_button(t("attr_delete")):
                    r = rows[keys.index(pick)]
                    conn = ziwei_attributes.connect()
                    ziwei_attributes.delete_row(conn, d=r["d"], shichen=r["shichen"],
                                                attribute=r["attribute"], owner=owner)
                    conn.close()
                    st.success(t("attr_deleted"))
                    st.rerun()
        else:
            st.caption(t("attr_list_empty"))

        path = ziwei_attributes.target_path(rows)
        if path:
            st.plotly_chart(attribute_path_chart(path, fc), use_container_width=True)
            st.caption(t("attr_path_caption"))
        else:
            st.caption(t("attr_path_empty"))

        up = st.file_uploader(t("attr_upload"), type=["csv"], key="ziwei_attr_upload")
        if up is None:
            return
        try:
            parsed = ziwei_attributes.parse_csv(up.read().decode("utf-8-sig"))
            n = ziwei_attributes.import_rows(parsed, owner=owner)
            st.success(t("attr_imported", n=n))
        except Exception as exc:
            st.error(f"{t('attr_import_failed')}: {exc}")
