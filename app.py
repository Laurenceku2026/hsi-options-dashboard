"""
恆指期權月度策略看板 — Streamlit（繁中 / English）
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from hsi_dashboard.algorithm import (
    ResonanceResult,
    attach_oi_delta,
    bullish_bearish_score,
    compute_oic_columns,
    detect_resonance,
    find_walls,
    label_flow_simple,
    walls_dataframe,
)
from hsi_dashboard.config import CONTRACT_MULTIPLIER, futu_host, futu_port, use_mock_default
from hsi_dashboard.data_fetcher import BoardExpiry, fetch_index_kline, fetch_spot_and_boards
from hsi_dashboard.history_store import (
    oi_for_date,
    previous_trading_day_key,
    save_today_snapshot,
    snapshot_path_display,
)
from hsi_dashboard.i18n import DEFAULT_LANG, board_label, render_title_and_lang, t
from hsi_dashboard.technical import enrich_technicals, hk_session_allows_signal, timing_hint
from hsi_dashboard.theory_sidebar import render_theory_sidebar
from hsi_dashboard.ziwei_twelve import render_ziwei_section

if "lang" not in st.session_state:
    st.session_state.lang = DEFAULT_LANG

st.set_page_config(page_title="恆指期權月度策略看板", layout="wide", page_icon="📊")


def init_fetch_session() -> int:
    """New browser session → new nonce → always fetch live on first paint."""
    if "fetch_nonce" not in st.session_state:
        st.session_state.fetch_nonce = time.time_ns()
    return int(st.session_state.fetch_nonce)


@st.cache_data(ttl=0, show_spinner=False)
def cached_market_bundle(host: str, port: int, use_mock: bool, fetch_nonce: int):
    return fetch_spot_and_boards(host, port, use_mock=use_mock)


@st.cache_data(ttl=0, show_spinner=False)
def cached_kline(host: str, port: int, use_mock: bool, fetch_nonce: int):
    return fetch_index_kline(host, port, use_mock=use_mock)


def process_chain(df: pd.DataFrame, spot: float, prev_oi: Optional[Dict[str, float]]) -> Tuple[pd.DataFrame, object]:
    work = attach_oi_delta(df, prev_oi)
    work = compute_oic_columns(work)
    work["flow_tag"] = work.apply(label_flow_simple, axis=1)
    walls = find_walls(work, spot)
    return work, walls


def localize_flow_tags(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "flow_tag" in out.columns:
        out["flow_tag"] = out["flow_tag"].replace({"CLOSE": t("flow_close")})
    return out


def resonance_text(res: ResonanceResult) -> str:
    if res.message_key == "res_detail":
        return t("res_detail", res=res.res_span, sup=res.sup_span, tol=res.tolerance)
    return t(res.message_key)


def oic_wall_chart(df: pd.DataFrame, spot: float, title: str) -> go.Figure:
    calls = df[df["option_type"] == "CALL"]
    puts = df[df["option_type"] == "PUT"]
    fig = go.Figure()
    fig.add_bar(x=calls["strike_price"], y=calls["oic_hkd"], name="Call OIC", marker_color="#e74c3c")
    fig.add_bar(x=puts["strike_price"], y=-puts["oic_hkd"], name="Put OIC", marker_color="#27ae60")
    fig.add_vline(x=spot, line_dash="dash", line_color="#2c3e50", annotation_text=t("chart_spot"))
    fig.update_layout(
        title=title,
        barmode="overlay",
        xaxis_title=t("chart_strike"),
        yaxis_title=t("chart_oic_y"),
        height=420,
        legend=dict(orientation="h"),
    )
    return fig


def delta_oi_heatmap(df: pd.DataFrame, title: str) -> go.Figure:
    pivot = (
        df.pivot_table(index="strike_price", columns="option_type", values="delta_oi", aggfunc="sum")
        .fillna(0)
        .sort_index()
    )
    fig = go.Figure(
        data=go.Heatmap(
            z=pivot.values.T,
            x=pivot.index,
            y=pivot.columns.tolist(),
            colorscale="RdYlGn",
            colorbar=dict(title="ΔOI"),
        )
    )
    fig.update_layout(title=title, xaxis_title=t("chart_strike"), height=320)
    return fig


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
    st.sidebar.header(t("sidebar_conn"))
    default_mock = use_mock_default()
    use_mock = st.sidebar.toggle(t("mock_toggle"), value=default_mock)
    host = st.sidebar.text_input(t("opend_host"), futu_host(), disabled=use_mock)
    port = int(st.sidebar.number_input(t("opend_port"), value=futu_port(), min_value=1, max_value=65535, disabled=use_mock))
    if st.sidebar.button(
        t("connect_ecs_opend"),
        type="primary",
        use_container_width=True,
        disabled=use_mock,
        key="btn_connect_opend",
    ):
        st.session_state.fetch_nonce = time.time_ns()
        st.rerun()
    st.sidebar.caption(t("connect_ecs_hint"))
    buy_ratio = st.sidebar.slider(t("buy_ratio"), 0.0, 1.0, 0.5, 0.05)
    save_snap = st.sidebar.checkbox(t("save_snap"), value=True)
    st.sidebar.markdown("---")
    render_ziwei_section()
    st.sidebar.caption(t("sidebar_foot", mult=CONTRACT_MULTIPLIER))
    return use_mock, save_snap, buy_ratio, host, port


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


def main():
    fetch_nonce = init_fetch_session()
    render_title_and_lang()
    st.caption(t("app_caption"))

    use_mock, save_snap, buy_ratio, host, port = sidebar_controls()

    endpoint = f"{host}:{port}"
    with st.spinner(t("fetching")):
        spot, boards, chains, err = cached_market_bundle(host, port, use_mock, fetch_nonce)
    fetch_time = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M:%S")
    if use_mock:
        st.sidebar.caption(t("last_fetch_mock", time=fetch_time))
    elif not err:
        st.sidebar.success(t("last_fetch_ok", time=fetch_time, endpoint=endpoint))
    if err:
        st.error(t("fetch_fail", err=err))
        st.info(t("fetch_hint"))
        return
    if not chains:
        st.warning(t("no_chain"))
        return

    prev_key = previous_trading_day_key()
    prev_oi = oi_for_date(prev_key) if prev_key else None
    if prev_key:
        st.success(t("snap_loaded", day=prev_key))
    else:
        st.info(t("snap_missing"))

    processed: List[pd.DataFrame] = []
    walls_list = []
    for raw in chains:
        df, walls = process_chain(raw, spot, prev_oi)
        processed.append(df)
        walls_list.append(walls)

    resonance = detect_resonance(walls_list)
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
                st.plotly_chart(
                    oic_wall_chart(df, spot, t("chart_wall_title", board=bl)),
                    use_container_width=True,
                )
            with right:
                st.markdown(t("top_call"))
                st.write(", ".join(f"{x:,.0f}" for x in walls.resistance_strikes) or "—")
                st.markdown(t("top_put"))
                st.write(", ".join(f"{x:,.0f}" for x in walls.support_strikes) or "—")
            st.plotly_chart(
                delta_oi_heatmap(df, t("chart_heat_title", board=bl)),
                use_container_width=True,
            )
            detail = localize_flow_tags(walls_dataframe(df, spot))
            show = detail[detail["open_interest"] > 0].copy()
            st.dataframe(show, use_container_width=True, height=360)

    st.markdown("---")
    st.subheader(t("tech_header"))
    kline = cached_kline(host, port, use_mock, fetch_nonce)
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

    if save_snap and not use_mock:
        all_codes = {}
        for df in processed:
            for _, row in df.iterrows():
                all_codes[row["code"]] = float(row["open_interest"])
        key = save_today_snapshot(all_codes)
        st.sidebar.success(t("snap_saved", day=key, path=snapshot_path_display()))


if __name__ == "__main__":
    main()