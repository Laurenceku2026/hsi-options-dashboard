"""
恆指期權月度策略看板 — Streamlit（繁中 / English）
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from hsi_dashboard.algorithm import (
    ResonanceResult,
    bullish_bearish_score,
    walls_dataframe,
)
from hsi_dashboard.config import (
    CONTRACT_MULTIPLIER,
    effective_use_mock,
    futu_host,
    futu_port,
    live_opend_enabled,
)
from hsi_dashboard.data_fetcher import BoardExpiry
from hsi_dashboard.history_store import (
    oi_for_date,
    previous_trading_day_key,
    save_today_snapshot,
    snapshot_path_display,
)
from hsi_dashboard.i18n import DEFAULT_LANG, board_label, render_title_and_lang, t
from hsi_dashboard.market_pipeline import DashboardData, load_dashboard_data
from hsi_dashboard.technical import enrich_technicals, hk_session_allows_signal, timing_hint
from hsi_dashboard.theory_sidebar import render_theory_sidebar
from hsi_dashboard.ziwei_twelve import render_ziwei_section

if "lang" not in st.session_state:
    st.session_state.lang = DEFAULT_LANG

_DASHBOARD_KEY = "dashboard_data"
_DASHBOARD_CTX_KEY = "dashboard_ctx"

st.set_page_config(page_title="恆指期權月度策略看板", layout="wide", page_icon="📊")


def _ctx_signature(host: str, port: int, use_mock: bool) -> str:
    return f"{host}:{port}:mock={use_mock}"


def refresh_dashboard(host: str, port: int, use_mock: bool, prev_oi: Optional[Dict[str, float]]) -> None:
    with st.spinner(t("fetching")):
        st.session_state[_DASHBOARD_KEY] = load_dashboard_data(
            host, port, use_mock=use_mock, prev_oi=prev_oi
        )
        st.session_state[_DASHBOARD_CTX_KEY] = _ctx_signature(host, port, use_mock)


def ensure_dashboard(
    host: str,
    port: int,
    use_mock: bool,
    prev_oi: Optional[Dict[str, float]],
    *,
    force: bool = False,
) -> None:
    sig = _ctx_signature(host, port, use_mock)
    stale = st.session_state.get(_DASHBOARD_CTX_KEY) != sig
    missing = _DASHBOARD_KEY not in st.session_state or st.session_state[_DASHBOARD_KEY] is None
    if force or missing or stale:
        refresh_dashboard(host, port, use_mock, prev_oi)


def localize_flow_tags(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "flow_tag" in out.columns:
        out["flow_tag"] = out["flow_tag"].replace({"CLOSE": t("flow_close")})
    return out


def resonance_text(res: ResonanceResult) -> str:
    if res.message_key == "res_detail":
        return t("res_detail", res=res.res_span, sup=res.sup_span, tol=res.tolerance)
    return t(res.message_key)


HSI_STRIKE_STEP = 50.0
STRIKES_PER_SIDE = 15
BAR_WIDTH = HSI_STRIKE_STEP * 0.82


def _strike_window(df: pd.DataFrame, spot: float) -> pd.DataFrame:
    lo, hi = spot - STRIKES_PER_SIDE * HSI_STRIKE_STEP, spot + STRIKES_PER_SIDE * HSI_STRIKE_STEP
    return df[(df["strike_price"] >= lo) & (df["strike_price"] <= hi)].copy()


def _chart_x_range(work: pd.DataFrame, spot: float) -> Tuple[float, float]:
    """Tight x-axis to strikes with data (±1 empty step), like chain viewers ±15 ATM."""
    pad = HSI_STRIKE_STEP
    if work.empty:
        band = STRIKES_PER_SIDE * HSI_STRIKE_STEP
        return spot - band, spot + band
    lo = max(work["strike_price"].min() - pad, spot - STRIKES_PER_SIDE * HSI_STRIKE_STEP)
    hi = min(work["strike_price"].max() + pad, spot + STRIKES_PER_SIDE * HSI_STRIKE_STEP)
    return float(lo), float(hi)


def oic_wall_chart(df: pd.DataFrame, spot: float, title: str) -> go.Figure:
    work = _strike_window(df[(df["open_interest"] > 0) & df["oic_hkd"].notna()], spot)
    calls = work[work["option_type"] == "CALL"]
    puts = work[work["option_type"] == "PUT"]
    bar_w = BAR_WIDTH
    fig = go.Figure()
    fig.add_bar(
        x=calls["strike_price"],
        y=calls["oic_hkd"],
        name="Call OIC",
        marker_color="#e74c3c",
        width=bar_w,
    )
    fig.add_bar(
        x=puts["strike_price"],
        y=-puts["oic_hkd"],
        name="Put OIC",
        marker_color="#27ae60",
        width=bar_w,
    )
    fig.add_vline(x=spot, line_dash="dash", line_color="#2c3e50", annotation_text=t("chart_spot"))
    lo, hi = _chart_x_range(work, spot)
    fig.update_layout(
        title=title,
        barmode="overlay",
        xaxis_title=t("chart_strike"),
        yaxis_title=t("chart_oic_y"),
        height=420,
        bargap=0.0,
        legend=dict(orientation="h"),
    )
    fig.update_xaxes(range=[lo, hi], dtick=HSI_STRIKE_STEP)
    return fig


def delta_oi_heatmap(df: pd.DataFrame, spot: float, title: str) -> Tuple[go.Figure, bool]:
    work = _strike_window(df[df["open_interest"] > 0], spot)
    use_delta = float(work["delta_oi"].abs().sum()) > 0
    value_col = "delta_oi" if use_delta else "open_interest"
    pivot = (
        work.pivot_table(index="strike_price", columns="option_type", values=value_col, aggfunc="sum")
        .fillna(0)
        .sort_index()
    )
    if pivot.empty:
        pivot = pd.DataFrame({"CALL": [0], "PUT": [0]}, index=[spot])
    z = pivot.values.T
    fig = go.Figure(
        data=go.Heatmap(
            z=z,
            x=pivot.index,
            y=pivot.columns.tolist(),
            colorscale="RdYlGn" if use_delta else "YlOrRd",
            colorbar=dict(title="ΔOI" if use_delta else "OI"),
        )
    )
    lo, hi = _chart_x_range(work, spot)
    fig.update_layout(title=title, xaxis_title=t("chart_strike"), height=300)
    fig.update_xaxes(range=[lo, hi], dtick=HSI_STRIKE_STEP)
    return fig, use_delta


def render_metrics(spot: float, walls_list: List, resonance: ResonanceResult):
    primary = walls_list[0] if walls_list else None
    pt = t("points")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(t("metric_spot"), f"{spot:,.2f}")
    if primary and primary.nearest_resistance:
        c2.metric(
            t("metric_call_wall"),
            f"{primary.nearest_resistance:,.0f}",
            f"+{primary.nearest_resistance - spot:.0f} {pt}",
        )
    else:
        c2.metric(t("metric_call_wall"), "—")
    if primary and primary.nearest_support:
        c3.metric(
            t("metric_put_wall"),
            f"{primary.nearest_support:,.0f}",
            f"{primary.nearest_support - spot:.0f} {pt}",
        )
    else:
        c3.metric(t("metric_put_wall"), "—")
    res_label = t("yes") if resonance.aligned else t("no")
    c4.metric(t("metric_resonance"), res_label, resonance_text(resonance)[:40])


def sidebar_controls() -> Tuple[bool, bool, float, str, int]:
    render_theory_sidebar()
    st.sidebar.markdown("---")
    use_mock = effective_use_mock()
    host = futu_host()
    port = futu_port()
    with st.sidebar.expander(t("sidebar_conn"), expanded=False):
        if not use_mock:
            st.caption(t("live_mode_banner"))
        st.text_input(t("opend_host"), value=host, disabled=True)
        st.number_input(t("opend_port"), value=port, disabled=True)
        st.caption(t("connect_ecs_hint"))
    buy_ratio = st.sidebar.slider(t("buy_ratio"), 0.0, 1.0, 0.5, 0.05)
    st.sidebar.markdown("---")
    render_ziwei_section()
    st.sidebar.caption(t("sidebar_foot", mult=CONTRACT_MULTIPLIER))
    return use_mock, True, buy_ratio, host, port


def render_timing(hint: dict) -> None:
    detail = ""
    if hint.get("detail_key"):
        detail = t(hint["detail_key"], **hint.get("detail_args", {}))
    key = hint.get("status_key", "status_neutral")
    if key == "status_opening":
        st.warning(detail)
    elif key == "status_tech":
        st.success(detail)
    elif key == "status_no_kline":
        st.info(t("status_no_kline"))
    else:
        st.write(detail)


def show_fetch_status(data: DashboardData, use_mock: bool) -> None:
    if use_mock:
        st.sidebar.caption(t("last_fetch_mock", time=data.fetched_at))
    elif not data.err:
        st.sidebar.success(t("last_fetch_ok", time=data.fetched_at, endpoint=data.endpoint))


def main():
    render_title_and_lang()
    st.caption(t("app_caption"))

    use_mock, save_snap, buy_ratio, host, port = sidebar_controls()

    prev_key = previous_trading_day_key()
    prev_oi = oi_for_date(prev_key) if prev_key else None

    if st.button(t("btn_manual_refresh"), type="primary", key="btn_manual_refresh"):
        ensure_dashboard(host, port, use_mock, prev_oi, force=True)
    else:
        ensure_dashboard(host, port, use_mock, prev_oi, force=False)

    data: DashboardData = st.session_state[_DASHBOARD_KEY]
    show_fetch_status(data, use_mock)

    if data.err:
        st.error(t("fetch_fail", err=data.err))
        st.info(t("fetch_hint"))
        return
    if not data.chains:
        st.warning(t("no_chain"))
        return

    spot = data.spot
    boards = data.boards
    processed = data.processed
    walls_list = data.walls_list
    resonance = data.resonance

    render_metrics(spot, walls_list, resonance)

    if resonance.aligned:
        st.markdown(t("resonance_banner"))
    st.caption(resonance_text(resonance))
    bull_ratio = bullish_bearish_score(processed[0], buy_ratio)
    st.caption(t("bull_caption", r=f"{buy_ratio:.0%}", bull=f"{bull_ratio:.1%}"))

    tab_labels = [f"{board_label(b.label)} ({b.strike_time[:10]})" for b in boards]
    tabs = st.tabs(tab_labels)

    for tab, board, df, walls in zip(tabs, boards, processed, walls_list):
        bl = board_label(board.label)
        with tab:
            left, right = st.columns([2, 1])
            with left:
                with st.expander(t("oic_how_read_expander"), expanded=False):
                    st.markdown(t("oic_how_read_body"))
                st.plotly_chart(
                    oic_wall_chart(df, spot, t("chart_wall_title", board=bl)),
                    use_container_width=True,
                )
            with right:
                st.markdown(t("top_call"))
                st.write(", ".join(f"{x:,.0f}" for x in walls.resistance_strikes) or "—")
                st.markdown(t("top_put"))
                st.write(", ".join(f"{x:,.0f}" for x in walls.support_strikes) or "—")
            st.markdown(f"**{t('heatmap_section')}**")
            heat_fig, used_delta = delta_oi_heatmap(df, spot, t("chart_heat_title", board=bl))
            if not used_delta:
                st.caption(t("heatmap_oi_fallback"))
            st.plotly_chart(heat_fig, use_container_width=True)
            st.caption(t("table_caption"))
            detail = localize_flow_tags(walls_dataframe(df, spot))
            show = detail[detail["open_interest"] > 0].copy()
            st.dataframe(show, use_container_width=True, height=360)

    st.markdown("---")
    st.subheader(t("tech_header"))
    kline = data.kline
    hint = timing_hint(kline, spot, walls_list[0].nearest_support if walls_list else None)
    render_timing(hint)

    if not kline.empty:
        tk = enrich_technicals(kline)
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=tk["time_key"], y=tk["close"], name=t("kline_close")))
        if "sma89" in tk.columns:
            fig.add_trace(go.Scatter(x=tk["time_key"], y=tk["sma89"], name="SMA89"))
        fig.update_layout(height=360, title=t("kline_title"))
        st.plotly_chart(fig, use_container_width=True)

    now_hk = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M %Z")
    session = t("session_ok") if hk_session_allows_signal() else t("session_wait")
    source = t("data_source_mock") if use_mock else t("data_source_live")
    st.caption(t("footer", now=now_hk, session=session, source=source))

    if save_snap and not use_mock and st.session_state.get("last_snap_nonce") != data.fetched_at:
        all_codes = {}
        for df in processed:
            for _, row in df.iterrows():
                all_codes[row["code"]] = float(row["open_interest"])
        key = save_today_snapshot(all_codes)
        st.session_state.last_snap_nonce = data.fetched_at
        st.sidebar.success(t("snap_saved", day=key, path=snapshot_path_display()))


if __name__ == "__main__":
    main()