"""
恒指期权月度策略看板 — Streamlit
纯数据看板，不含下单。需富途 OpenD（本地 SSH 隧道或内网）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from hsi_dashboard.algorithm import (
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
from hsi_dashboard.technical import enrich_technicals, hk_session_allows_signal, timing_hint

st.set_page_config(page_title="恒指期权月度策略看板", layout="wide", page_icon="📊")

CACHE_TTL = 300


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_market_bundle(host: str, port: int, use_mock: bool):
    return fetch_spot_and_boards(host, port, use_mock=use_mock)


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_kline(host: str, port: int, use_mock: bool):
    return fetch_index_kline(host, port, use_mock=use_mock)


def process_chain(df: pd.DataFrame, spot: float, prev_oi: Optional[Dict[str, float]]) -> Tuple[pd.DataFrame, object]:
    work = attach_oi_delta(df, prev_oi)
    work = compute_oic_columns(work)
    work["flow_tag"] = work.apply(label_flow_simple, axis=1)
    walls = find_walls(work, spot)
    return work, walls


def oic_wall_chart(df: pd.DataFrame, spot: float, title: str) -> go.Figure:
    calls = df[df["option_type"] == "CALL"]
    puts = df[df["option_type"] == "PUT"]
    fig = go.Figure()
    fig.add_bar(x=calls["strike_price"], y=calls["oic_hkd"], name="Call OIC", marker_color="#e74c3c")
    fig.add_bar(x=puts["strike_price"], y=-puts["oic_hkd"], name="Put OIC", marker_color="#27ae60")
    fig.add_vline(x=spot, line_dash="dash", line_color="#2c3e50", annotation_text="现价")
    fig.update_layout(
        title=title,
        barmode="overlay",
        xaxis_title="行权价",
        yaxis_title="OIC (港元，Put 向下)",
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
    fig.update_layout(title=title, xaxis_title="行权价", height=320)
    return fig


def render_header(spot: float, walls_list: List, resonance: bool, resonance_detail: str):
    primary = walls_list[0] if walls_list else None
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("恒指现价", f"{spot:,.2f}")
    if primary and primary.nearest_resistance:
        c2.metric("最近 Call 墙", f"{primary.nearest_resistance:,.0f}", f"+{primary.nearest_resistance - spot:.0f} 点")
    else:
        c2.metric("最近 Call 墙", "—")
    if primary and primary.nearest_support:
        c3.metric("最近 Put 墙", f"{primary.nearest_support:,.0f}", f"{primary.nearest_support - spot:.0f} 点")
    else:
        c3.metric("最近 Put 墙", "—")
    c4.metric("三盘共振", "是" if resonance else "否", resonance_detail[:40] if resonance_detail else "")


def sidebar_controls() -> Tuple[bool, bool, float, str, int]:
    st.sidebar.header("连接与模式")
    default_mock = use_mock_default()
    use_mock = st.sidebar.toggle("演示数据（无 OpenD）", value=default_mock)
    host = st.sidebar.text_input("OpenD Host", futu_host(), disabled=use_mock)
    port = int(st.sidebar.number_input("OpenD Port", value=futu_port(), min_value=1, max_value=65535, disabled=use_mock))
    buy_ratio = st.sidebar.slider("主动买占比 r（无逐笔时假设）", 0.0, 1.0, 0.5, 0.05)
    save_snap = st.sidebar.checkbox("刷新后保存今日 OI 快照", value=True)
    st.sidebar.markdown("---")
    st.sidebar.subheader("紫微流日备忘")
    ziwei_note = st.sidebar.text_area("手动记录（仅供交叉验证）", height=120, placeholder="日期 / 行权价 / 操作…")
    if ziwei_note:
        st.sidebar.caption(ziwei_note)
    st.sidebar.caption(f"合约乘数 {CONTRACT_MULTIPLIER}；OI 为 T-1 披露。")
    return use_mock, save_snap, buy_ratio, host, port


def main():
    st.title("恒指期权月度策略看板")
    st.caption("识别 Call/Put 墙 · 三盘共振 · 技术面辅助 · 纯看板不下单")

    use_mock, save_snap, buy_ratio, host, port = sidebar_controls()

    with st.spinner("拉取行情与期权链…"):
        spot, boards, chains, err = cached_market_bundle(host, port, use_mock)
    if err:
        st.error(f"数据获取失败：{err}")
        st.info("请确认 OpenD 已启动，且本机 SSH 隧道：`ssh -L 11111:127.0.0.1:11111 root@115.29.227.169`")
        return
    if not chains:
        st.warning("未获取到期权链。")
        return

    prev_key = previous_trading_day_key()
    prev_oi = oi_for_date(prev_key) if prev_key else None
    if prev_key:
        st.success(f"已载入 OI 快照：{prev_key}（用于 ΔOI）")
    else:
        st.info("尚无历史 OI 快照，ΔOI 显示为 0；勾选侧边栏保存后次日可计算增减。")

    processed: List[pd.DataFrame] = []
    walls_list = []
    for raw in chains:
        df, walls = process_chain(raw, spot, prev_oi)
        processed.append(df)
        walls_list.append(walls)

    resonance, resonance_detail = detect_resonance(walls_list)
    render_header(spot, walls_list, resonance, resonance_detail)

    if resonance:
        st.markdown("**三盘共振**：近月 / 次月 / 季月支撑与阻力区间一致，可信度提示上调。")
    st.caption(resonance_detail)
    bull_ratio = bullish_bearish_score(processed[0], buy_ratio)
    st.caption(f"近月多空力量占比（按 ΔOI×行权价×50 与 r={buy_ratio:.0%} 估算）：看多 {bull_ratio:.1%}")

    tab_labels = [f"{b.label} ({b.strike_time[:10]})" for b in boards]
    tabs = st.tabs(tab_labels)

    for tab, board, df, walls in zip(tabs, boards, processed, walls_list):
        with tab:
            left, right = st.columns([2, 1])
            with left:
                st.plotly_chart(oic_wall_chart(df, spot, f"{board.label} 期权墙 OIC 分布"), use_container_width=True)
            with right:
                st.markdown("**Top 阻力 Call 墙**")
                st.write(", ".join(f"{x:,.0f}" for x in walls.resistance_strikes) or "—")
                st.markdown("**Top 支撑 Put 墙**")
                st.write(", ".join(f"{x:,.0f}" for x in walls.support_strikes) or "—")
            st.plotly_chart(delta_oi_heatmap(df, f"{board.label} ΔOI 热力"), use_container_width=True)
            detail = walls_dataframe(df, spot)
            show = detail[detail["open_interest"] > 0].copy()
            st.dataframe(show, use_container_width=True, height=360)

    st.markdown("---")
    st.subheader("技术面择时")
    kline = cached_kline(host, port, use_mock)
    hint = timing_hint(kline, spot, walls_list[0].nearest_support if walls_list else None)
    if hint["status"] == "开盘博弈时段":
        st.warning(hint["detail"])
    elif hint["status"] == "技术提示":
        st.success(hint["detail"])
    else:
        st.write(hint["detail"])

    if not kline.empty:
        tk = enrich_technicals(kline)
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=tk["time_key"], y=tk["close"], name="收盘"))
        if "sma89" in tk.columns:
            fig.add_trace(go.Scatter(x=tk["time_key"], y=tk["sma89"], name="SMA89"))
        fig.update_layout(height=360, title="恒指日 K")
        st.plotly_chart(fig, use_container_width=True)

    now_hk = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M %Z")
    st.caption(f"香港时间 {now_hk} · 缓存 {CACHE_TTL}s · 信号时段：{'9:30 后可出方向' if hk_session_allows_signal() else '开盘博弈仅观察'}")

    if save_snap and not use_mock:
        all_codes = {}
        for df in processed:
            for _, row in df.iterrows():
                all_codes[row["code"]] = float(row["open_interest"])
        key = save_today_snapshot(all_codes)
        st.sidebar.success(f"已写入 OI 快照 {key}\n`{snapshot_path_display()}`")


if __name__ == "__main__":
    main()