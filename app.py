"""
恆指期權月度策略看板 — Streamlit（繁中 / English）
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from hsi_dashboard.algorithm import (
    ResonanceResult,
    apply_flow_tags,
    bullish_bearish_score,
    detect_resonance,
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
from hsi_dashboard.i18n import (
    DEFAULT_LANG,
    board_label,
    palace_full,
    render_title_and_lang,
    sync_lang_from_widget,
    t,
)
from hsi_dashboard.ui_typography import (
    apply_plotly_layout_defaults,
    inject_dashboard_typography,
    render_note,
)
from hsi_dashboard.ai_insight import (
    build_board_profiles,
    build_cross_month_totals,
    build_oic_context,
    build_tri_board_overview,
    render_ai_oic_insight,
)
from hsi_dashboard.market_pipeline import DashboardData, load_display_data
from hsi_dashboard.technical import enrich_technicals, hk_session_allows_signal, timing_hint
from hsi_dashboard.theory_sidebar import render_theory_sidebar
from hsi_dashboard.ziwei_twelve import render_ziwei_section
from hsi_dashboard.ziwei_auto import build_ziwei_suggestions
from hsi_dashboard.turnover_flow import (
    build_flow_frame,
    flow_totals,
    net_table,
    turnover_flow_chart,
)
from hsi_dashboard.tick_flow import tick_coverage_state, tick_source_summary
from hsi_dashboard.contract_abx import contract_abx_table, split_blocks
from hsi_dashboard.export_excel import build_workbook
from hsi_dashboard import (
    abx_metrics, account_ui, admin_ui, daily_view, horizon_view, index_check,
    master_view, news_ui, paper_ui, review_view, simulator_ui, strike_view, tech_overlay,
)

if "lang" not in st.session_state:
    st.session_state.lang = DEFAULT_LANG

_DASHBOARD_KEY = "dashboard_data"
_DASHBOARD_CTX_KEY = "dashboard_ctx"
_DASHBOARD_LOAD_KEY = "dashboard_load_ts"
_MIN_UI_REFRESH_INTERVAL = 2.0
_AI_STALE_R_KEY = "ai_stale_due_r"
_BUY_RATIO_SLIDER_KEY = "buy_ratio_slider"
_NAV_KEY = "top_nav"

# The section buttons must all look clickable. Streamlit's default primary
# button uses the theme's red primaryColor and secondary buttons are almost
# invisible, so scope an explicit blue/white pair to the three nav columns
# via marker spans placed inside each column (:has() works in modern browsers).
_NAV_CSS = """
<style>
div[data-testid="stColumn"]:has(.hsi-nav-marker) div[data-testid="stButton"] button {
  border: 2px solid #1f6feb !important;
  background-color: #ffffff !important;
  color: #12489b !important;
  font-weight: 700 !important;
  font-size: 1.05rem !important;
  border-radius: 10px !important;
  padding: 0.6rem 0.4rem !important;
  min-height: 3.1rem !important;
  box-shadow: 0 2px 7px rgba(31,111,235,0.18) !important;
  transition: all 0.15s ease-in-out !important;
}
div[data-testid="stColumn"]:has(.hsi-nav-marker) div[data-testid="stButton"] button:hover {
  background-color: #eaf2ff !important;
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(31,111,235,0.30) !important;
}
div[data-testid="stColumn"]:has(.hsi-nav-active) div[data-testid="stButton"] button {
  background-color: #1f6feb !important;
  color: #ffffff !important;
  box-shadow: 0 4px 14px rgba(31,111,235,0.45) !important;
}
div[data-testid="stColumn"]:has(.hsi-nav-active) div[data-testid="stButton"] button:hover {
  background-color: #1a5fd0 !important;
}
</style>
"""


def _nav_marker(active: bool) -> str:
    cls = "hsi-nav-marker hsi-nav-active" if active else "hsi-nav-marker"
    return f'<span class="{cls}" style="display:none" aria-hidden="true"></span>'

# The selectbox's new value is already in session_state when the rerun starts;
# apply it here so the very first element (title, sidebar, tab title) uses the
# newly selected language instead of lagging one rerun behind.
sync_lang_from_widget("main_lang_select")
st.set_page_config(page_title=t("app_title"), layout="wide", page_icon="📊")


def _ctx_signature(host: str, port: int, use_mock: bool) -> str:
    return f"{host}:{port}:mock={use_mock}"


def _clear_ai_insight_state() -> None:
    for key in list(st.session_state.keys()):
        if isinstance(key, str) and (
            key.startswith("ai_insight::")
            or key.startswith("ai_err::")
            or key.startswith("ai_open::")
            or key.startswith("ai_warn::")
        ):
            del st.session_state[key]


def _clear_ai_for_r_change() -> None:
    """Streamlit slider on_change: user moved r → drop cached AI text."""
    _clear_ai_insight_state()
    st.session_state[_AI_STALE_R_KEY] = True


def _empty_dashboard(endpoint: str) -> DashboardData:
    return DashboardData(
        spot=0.0,
        boards=[],
        chains=[],
        processed=[],
        walls_list=[],
        resonance=detect_resonance([]),
        kline=pd.DataFrame(),
        err=None,
        fetched_at="",
        endpoint=endpoint,
    )


def refresh_dashboard(host: str, port: int, use_mock: bool, prev_oi: Optional[Dict[str, float]]) -> None:
    # Shared-snapshot mode: a manual refresh only asks for the newest finished
    # board written by the single-writer capture unit.  It never opens a new
    # OpenD session, so N users clicking refresh costs N cheap SQLite reads.
    with st.spinner(t("fetching")):
        st.session_state[_DASHBOARD_KEY] = load_display_data(
            host, port, use_mock=use_mock, prev_oi=prev_oi
        )
        st.session_state[_DASHBOARD_CTX_KEY] = _ctx_signature(host, port, use_mock)
        st.session_state[_DASHBOARD_LOAD_KEY] = time.time()
        _clear_ai_insight_state()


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
    endpoint = f"{host}:{port}"
    if missing:
        st.session_state[_DASHBOARD_KEY] = _empty_dashboard(endpoint)
        st.session_state[_DASHBOARD_CTX_KEY] = sig
    # Small debounce against double-clicks / rapid reruns.  Reading the shared
    # snapshot is cheap, but this also protects the single-flight fallback.
    last = float(st.session_state.get(_DASHBOARD_LOAD_KEY, 0.0) or 0.0)
    if (force or stale) and time.time() - last >= _MIN_UI_REFRESH_INTERVAL:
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
# 專業看板常見：ATM 左右各約 20–30 檔（50 點步長）；恒指遠價 OIC 堆積也要納入
STRIKES_PER_SIDE = 30
BAR_WIDTH = HSI_STRIKE_STEP * 0.92


def _strike_window(df: pd.DataFrame, spot: float) -> pd.DataFrame:
    lo, hi = spot - STRIKES_PER_SIDE * HSI_STRIKE_STEP, spot + STRIKES_PER_SIDE * HSI_STRIKE_STEP
    return df[(df["strike_price"] >= lo) & (df["strike_price"] <= hi)].copy()


def _chart_x_range(_work: pd.DataFrame, spot: float) -> Tuple[float, float]:
    """Fixed ±N strikes window (chain-style grid), not cropped to OI-only span."""
    band = STRIKES_PER_SIDE * HSI_STRIKE_STEP
    return float(spot - band), float(spot + band)


def _chart_x_dtick(lo: float, hi: float) -> float:
    """Strike labels: avoid every-50pt clutter on wide ±30 windows (pro charts use ~250–500)."""
    span = hi - lo
    if span > 2600:
        return 500.0
    if span > 1800:
        return 250.0
    return 100.0


def oic_wall_chart(df: pd.DataFrame, spot: float, title: str) -> go.Figure:
    work = _strike_window(df[(df["open_interest"] > 0) & df["oic_hkd"].notna()], spot)
    calls = work[work["option_type"] == "CALL"]
    puts = work[work["option_type"] == "PUT"]
    bar_w = BAR_WIDTH
    fig = go.Figure()
    fig.add_bar(
        x=calls["strike_price"],
        y=calls["oic_hkd"],
        name=t("legend_call_oic"),
        marker_color="#e74c3c",
        width=bar_w,
        legendgroup="oic",
    )
    fig.add_bar(
        x=puts["strike_price"],
        y=-puts["oic_hkd"],
        name=t("legend_put_oic"),
        marker_color="#27ae60",
        width=bar_w,
        legendgroup="oic",
    )
    fig.add_vline(
        x=spot,
        line_dash="dash",
        line_color="#2c3e50",
        annotation_text=t("chart_spot"),
        annotation_position="top",
    )
    lo, hi = _chart_x_range(work, spot)
    apply_plotly_layout_defaults(
        fig,
        title=title,
        barmode="overlay",
        xaxis_title=t("chart_strike"),
        yaxis_title=t("chart_oic_y"),
        height=500,
        bargap=0.06,
        margin=dict(l=56, r=40, t=96, b=72),
        legend=dict(
            orientation="v",
            xref="paper",
            yref="paper",
            x=1.0,
            xanchor="right",
            y=1.0,
            yanchor="bottom",
            bgcolor="rgba(255,255,255,0.96)",
            bordercolor="#d0d7de",
            borderwidth=1,
            font=dict(size=12),
        ),
    )
    dt = _chart_x_dtick(lo, hi)
    fig.update_xaxes(
        range=[lo, hi],
        dtick=dt,
        tickangle=-35,
        tickformat=",",
        showgrid=True,
    )
    return fig


def oic_strike_summary(df: pd.DataFrame, spot: float) -> str:
    win = _strike_window(df, spot)
    listed = int(win["strike_price"].nunique()) if not win.empty else 0
    with_oi = (
        int(win.loc[win["open_interest"] > 0, "strike_price"].nunique()) if not win.empty else 0
    )
    return t("oic_strike_count", per_side=STRIKES_PER_SIDE, listed=listed, with_oi=with_oi)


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
    apply_plotly_layout_defaults(
        fig,
        title=title,
        xaxis_title=t("chart_strike"),
        height=320,
    )
    dt = _chart_x_dtick(lo, hi)
    fig.update_xaxes(range=[lo, hi], dtick=dt, tickangle=-35, tickformat=",")
    return fig, use_delta


_TURNOVER_VALUE_KEY = "turnover_flow_value"
_TURNOVER_STEP = 200.0


def _flow_labels() -> dict:
    return {
        "LC": t("turnover_lc"),
        "SP": t("turnover_sp"),
        "LP": t("turnover_lp"),
        "SC": t("turnover_sc"),
        "C_NEUTRAL": t("turnover_cn"),
        "P_NEUTRAL": t("turnover_pn"),
        "strike": t("chart_strike"),
    }


def render_turnover_flow_section(
    df: pd.DataFrame, board: str, buy_ratio: float, value_col: str
) -> None:
    """A/B/X turnover distribution + LC-SP vs LP-SC net table (one board)."""
    st.markdown(f"**{t('turnover_section')}**")
    with st.expander(t("turnover_how_expander"), expanded=False):
        render_note(t("turnover_how_body"))

    axis = t("turnover_axis_volume") if value_col == "volume" else t("turnover_axis_turnover")

    flow = build_flow_frame(df, buy_ratio, value_col=value_col, strike_step=_TURNOVER_STEP)
    st.plotly_chart(
        turnover_flow_chart(
            flow,
            t("turnover_chart_title", board=board, step=int(_TURNOVER_STEP)),
            _flow_labels(),
            value_axis=axis,
        ),
        use_container_width=True,
    )
    totals = flow_totals(flow)
    render_note(
        t(
            "turnover_caption",
            bull=f"{totals['bullish']:,.0f}",
            bear=f"{totals['bearish']:,.0f}",
            neutral=f"{totals['neutral']:,.0f}",
        )
    )

    # Source badge: real tick A/B/X vs price+r proxy, per board.
    src = tick_source_summary([df])
    if src["real"] > 0:
        st.caption(
            t(
                "turnover_source_tick",
                real=src["real"],
                total=src["total"],
                sample=src["tick_sample"],
            )
        )
    else:
        st.caption(t("turnover_source_proxy"))

    st.markdown(f"**{t('turnover_net_title')}**")
    table = net_table(flow)
    if table.empty:
        st.caption(t("turnover_empty"))
    else:
        shown = table.rename(
            columns={
                "strike_price": t("chart_strike"),
                "lc_sp": t("turnover_col_lc_sp"),
                "lp_sc": t("turnover_col_lp_sc"),
            }
        )
        st.dataframe(shown, use_container_width=True, height=280)
    st.caption(t("turnover_proxy_note"))

    # Contract-level A/B/X + C Com detail sheet.
    with st.expander(t("abx_section"), expanded=False):
        render_note(t("abx_how"))
        abx = contract_abx_table(df, value_col=value_col, buy_ratio=buy_ratio)
        if abx.empty:
            st.caption(t("abx_empty"))
        else:
            colmap = {
                "code": t("abx_col_code"),
                "strike_price": t("chart_strike"),
                "N": t("abx_col_n"),
                "A": t("abx_col_a"),
                "B": t("abx_col_b"),
                "X": t("abx_col_x"),
                "C Com": t("abx_col_com"),
                "turnover": t("abx_col_turnover"),
                "volume": t("abx_col_volume"),
                "source": t("abx_col_source"),
            }
            for otype, block in split_blocks(abx):
                title = t("abx_call_block") if otype == "CALL" else t("abx_put_block")
                st.markdown(f"**{title}**")
                st.dataframe(block.rename(columns=colmap), use_container_width=True, height=240)
            st.caption(t("abx_legend"))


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
    c4.metric(t("metric_resonance"), res_label)


def sidebar_controls() -> Tuple[bool, bool, float, str, int, Any]:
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
    # r is still used for contracts without a tick sample, plus two legacy
    # ΔOI metrics. Show live coverage instead of hiding the control: only a
    # full-coverage session makes r truly inert.
    cached = st.session_state.get(_DASHBOARD_KEY)
    chains = getattr(cached, "processed", None) if cached is not None else None
    cov = tick_coverage_state(tick_source_summary(chains or []))
    if _BUY_RATIO_SLIDER_KEY not in st.session_state:
        st.session_state[_BUY_RATIO_SLIDER_KEY] = 0.5
    buy_ratio = st.sidebar.slider(
        t("buy_ratio"),
        min_value=0.0,
        max_value=1.0,
        step=0.05,
        key=_BUY_RATIO_SLIDER_KEY,
        on_change=_clear_ai_for_r_change,
        disabled=bool(cov["disabled"]),
    )
    state_slot = st.sidebar.empty()
    state_slot.caption(t(f"buy_ratio_state_{cov['state']}", **cov))
    st.sidebar.caption(t("buy_ratio_note", mult=CONTRACT_MULTIPLIER))
    return use_mock, True, buy_ratio, host, port, state_slot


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


def render_ziwei_crosscheck(ctx: dict) -> None:
    """Palace x data table (8 auto items) + readiness and missing-data list."""
    with st.expander(t("ziwei_table_title"), expanded=False):
        render_note(t("ziwei_table_note"))
        rows = []
        for r in ctx["rows"]:
            suggested = t(r["suggested"])
            current = st.session_state.get(
                f"ziwei_palace_{r['palace']}", t("ziwei_mood_neutral")
            )
            rows.append(
                {
                    t("ziwei_col_palace"): palace_full(r["palace"]),
                    t("ziwei_col_metric"): t(r["metric"]),
                    t("ziwei_col_value"): r["value"],
                    t("ziwei_col_suggest"): suggested,
                    t("ziwei_col_current"): current,
                    t("ziwei_col_match"): (
                        t("ziwei_match_yes") if current == suggested else t("ziwei_match_no")
                    ),
                    t("ziwei_col_ready"): (
                        t("ziwei_ready_yes") if r.get("ready", True) else t("ziwei_ready_no")
                    ),
                    t("ziwei_col_reason"): t(r["reason"]) if r.get("reason") else "—",
                }
            )
        st.dataframe(pd.DataFrame(rows), use_container_width=True, height=300)

        readiness = ctx.get(
            "readiness", {"ready": len(rows), "total": len(rows), "missing": []}
        )
        st.markdown(f"**{t('ziwei_readiness_title')}**")
        st.caption(
            t(
                "ziwei_readiness_summary",
                ready=readiness["ready"],
                total=readiness["total"],
                missing=len(readiness["missing"]),
            )
        )
        st.markdown(f"**{t('ziwei_missing_title')}**")
        missing = readiness["missing"]
        if not missing:
            st.caption(t("ziwei_missing_none"))
        else:
            for item in missing:
                st.caption(
                    t(
                        "ziwei_missing_item",
                        name=palace_full(item["palace"]),
                        reason=t(item["reason"]),
                    )
                )


def show_fetch_status(data: DashboardData, use_mock: bool) -> None:
    if use_mock:
        st.sidebar.caption(t("last_fetch_mock", time=data.fetched_at))
    elif not data.err:
        st.sidebar.success(t("last_fetch_ok", time=data.fetched_at, endpoint=data.endpoint))


def _render_shared_sidebar() -> Tuple[Tuple[bool, bool, float, str, int, Any], Dict[str, Any]]:
    """Render the same sidebar on all three sections, not only the live board.

    Returns the sidebar values (reused by the live board) and the twelve-palace
    context used by the Excel export.  Data is read from the cached dashboard,
    so switching sections never triggers an extra Futu fetch.
    """
    side = sidebar_controls()
    use_mock, save_snap, buy_ratio, host, port, r_state_slot = side
    prev_key = previous_trading_day_key()
    prev_oi = oi_for_date(prev_key) if prev_key else None
    ensure_dashboard(host, port, use_mock, prev_oi, force=False)
    data: DashboardData = st.session_state[_DASHBOARD_KEY]
    show_fetch_status(data, use_mock)

    ziwei_ctx: Dict[str, Any] = {"rows": []}
    if data.fetched_at and data.processed:
        cov = tick_coverage_state(tick_source_summary(data.processed))
        r_state_slot.caption(t(f"buy_ratio_state_{cov['state']}", **cov))
        processed = [apply_flow_tags(df, buy_ratio) for df in data.processed]
        flow_choice = st.session_state.get(_TURNOVER_VALUE_KEY)
        flow_value_col = (
            "volume" if flow_choice == t("turnover_value_volume") else "turnover"
        )
        has_doi = (
            (processed[0]["delta_oi"].fillna(0) != 0).any()
            if not processed[0].empty
            else False
        )
        ziwei_ctx = build_ziwei_suggestions(
            processed=processed,
            walls_list=data.walls_list,
            resonance_aligned=data.resonance.aligned,
            kline=data.kline,
            spot=data.spot,
            value_col=flow_value_col,
            buy_ratio=buy_ratio,
            strike_step=_TURNOVER_STEP,
            tick_summary=tick_source_summary(processed),
            session_ok=hk_session_allows_signal(),
            has_delta_oi=has_doi,
        )
        st.sidebar.markdown("---")
        render_ziwei_section(ziwei_ctx)
    return side, ziwei_ctx


def _on_export_click() -> None:
    """Charge one use when the Excel file is actually downloaded."""
    if account_ui.charge("excel_export"):
        account_ui.bump("excel_export")


def main():
    sync_lang_from_widget("main_lang_select")
    account_ui.handle_checkout_return()
    account_ui.handle_password_reset_return()
    inject_dashboard_typography()
    # One bridge for the whole app: covers the admin sign-in, the account
    # dialog (login/register/change password) and any other password input.
    from hsi_dashboard.autofill_sync import render_autofill_sync
    render_autofill_sync()
    # Public dashboard: content needs no login. The sidebar account header only
    # reports identity / remaining uses and offers the upgrade entry.
    account_ui.render_account_header()
    try:
        # The admin console is reachable only through the top-right gear. When
        # it owns the page, the public dashboard is skipped for that session.
        if admin_ui.render_admin_screen():
            return
        _main_body()
    finally:
        account_ui.render_account_footer()


def _render_live_board(
    side: Tuple[bool, bool, float, str, int, Any], ziwei_ctx: Dict[str, Any]
):
    use_mock, save_snap, buy_ratio, host, port, r_state_slot = side

    prev_key = previous_trading_day_key()
    prev_oi = oi_for_date(prev_key) if prev_key else None

    refresh_clicked = st.button(
        t("btn_manual_refresh"),
        type="primary",
        key="btn_manual_refresh",
        disabled=not account_ui.can_consume(),
    )
    if refresh_clicked:
        if account_ui.charge("manual_refresh"):
            ensure_dashboard(host, port, use_mock, prev_oi, force=True)
            account_ui.bump("manual_refresh")
    else:
        ensure_dashboard(host, port, use_mock, prev_oi, force=False)

    data: DashboardData = st.session_state[_DASHBOARD_KEY]
    # The sidebar renders before the refresh runs, so repaint the coverage
    # caption with the freshly loaded chains (no one-frame stale hint).
    if data.fetched_at and data.processed:
        cov_now = tick_coverage_state(tick_source_summary(data.processed))
        r_state_slot.caption(t(f"buy_ratio_state_{cov_now['state']}", **cov_now))

    if not data.fetched_at and not data.err:
        st.info(t("click_refresh_prompt"))
        return

    if data.err:
        st.error(t("fetch_fail", err=data.err))
        if any(k in str(data.err) for k in ("頻率太高", "頻率過高", "30秒最多", "rate limit", "限速")):
            st.info(t("chain_rate_limit_hint"))
        else:
            st.info(t("fetch_hint"))
        return
    if not data.chains:
        st.warning(t("no_chain"))
        return

    spot = data.spot
    boards = data.boards
    processed = [apply_flow_tags(df, buy_ratio) for df in data.processed]
    walls_list = data.walls_list
    resonance = data.resonance

    kline = data.kline
    hint = timing_hint(kline, spot, walls_list[0].nearest_support if walls_list else None)
    tech_hint = ""
    if hint.get("detail_key"):
        tech_hint = t(hint["detail_key"], **hint.get("detail_args", {}))

    bull_ratio = bullish_bearish_score(processed[0], buy_ratio)
    has_doi = (processed[0]["delta_oi"].fillna(0) != 0).any() if not processed[0].empty else False
    bull_text = f"{bull_ratio:.1%}" if has_doi else "—（ΔOI 皆 0，請勾選保存 OI 快照後次日刷新）"

    # Shared metric selector for all three boards (single widget key).
    flow_choice = st.radio(
        t("turnover_metric"),
        options=[t("turnover_value_turnover"), t("turnover_value_volume")],
        key=_TURNOVER_VALUE_KEY,
        horizontal=True,
    )
    flow_value_col = "volume" if flow_choice == t("turnover_value_volume") else "turnover"

    # Twelve-palace context is computed once in the shared sidebar so all
    # three sections show the same suggestions.
    render_metrics(spot, walls_list, resonance)
    # ① A/B/X headline indicators, derived from the same chain data.
    abx_metrics.render(processed[0], buy_ratio, value_col=flow_value_col,
                       strike_step=_TURNOVER_STEP)
    daily_view.render_totals_section(processed, buy_ratio, flow_value_col)

    if resonance.aligned:
        render_note(t("resonance_banner"))
    render_note(f"**{resonance_text(resonance)}**")
    render_note(t("bull_caption", r=f"{buy_ratio:.0%}", bull=bull_text))

    # Excel export: all three boards in one multi-sheet workbook.
    src_all = tick_source_summary(processed)
    source_text = (
        t(
            "turnover_source_tick",
            real=src_all["real"],
            total=src_all["total"],
            sample=src_all["tick_sample"],
        )
        if src_all["real"] > 0
        else t("turnover_source_proxy")
    ).replace("**", "")
    try:
        xlsx_bytes = build_workbook(
            lang=st.session_state.lang,
            spot=spot,
            boards=boards,
            processed=processed,
            walls_list=walls_list,
            resonance_text=resonance_text(resonance),
            endpoint=data.endpoint,
            fetched_at=data.fetched_at,
            value_col=flow_value_col,
            buy_ratio=buy_ratio,
            strike_step=_TURNOVER_STEP,
            source=source_text,
            ziwei_rows=ziwei_ctx["rows"],
            ziwei_meta={
                "generated_at": datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime(
                    "%Y-%m-%d %H:%M %Z"
                ),
                "scope": flow_value_col,
                "current": {
                    r["palace"]: st.session_state.get(
                        f"ziwei_palace_{r['palace']}", t("ziwei_mood_neutral")
                    )
                    for r in ziwei_ctx["rows"]
                },
            },
        )
        st.download_button(
            t("export_button"),
            data=xlsx_bytes,
            file_name=f"HSI_options_{datetime.now(ZoneInfo('Asia/Hong_Kong')).strftime('%Y%m%d_%H%M')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            disabled=not account_ui.can_consume(),
            on_click=_on_export_click,
        )
        st.caption(t("export_caption"))
    except Exception as exc:
        st.caption(f"Excel export unavailable: {exc}")

    tab_labels = [f"{board_label(b.label)} ({b.strike_time[:10]})" for b in boards]
    tabs = st.tabs(tab_labels)

    # All monthly boards (2612 -> 2703) are shown; previously tabs[:-1]
    # silently dropped the last board and the fetcher only returned three.
    for tab, board, df, walls in zip(tabs, boards, processed, walls_list):
        bl = board_label(board.label)
        with tab:
            left, right = st.columns([2, 1])
            with left:
                with st.expander(t("oic_how_read_expander"), expanded=False):
                    render_note(t("oic_how_read_body"))
                st.plotly_chart(
                    oic_wall_chart(df, spot, t("chart_wall_title", board=bl)),
                    use_container_width=True,
                )
                render_note(oic_strike_summary(df, spot))
            with right:
                st.markdown(t("top_call"))
                st.write(", ".join(f"{x:,.0f}" for x in walls.resistance_strikes) or "—")
                st.markdown(t("top_put"))
                st.write(", ".join(f"{x:,.0f}" for x in walls.support_strikes) or "—")
            st.markdown("---")
            render_turnover_flow_section(df, bl, buy_ratio, flow_value_col)
            st.markdown("---")
            st.markdown(f"**{t('heatmap_section')}**")
            with st.expander(t("heatmap_how_expander"), expanded=False):
                render_note(t("heatmap_how_body"))
            heat_fig, used_delta = delta_oi_heatmap(df, spot, t("chart_heat_title", board=bl))
            if not used_delta:
                st.caption(t("heatmap_oi_fallback"))
            st.plotly_chart(heat_fig, use_container_width=True)
            render_note(t("table_caption"))
            detail = localize_flow_tags(walls_dataframe(df, spot))
            show = detail[detail["open_interest"] > 0].copy()
            st.dataframe(show, use_container_width=True, height=360)

    st.markdown("---")
    strike_view.render_all_contract_view(processed, boards, buy_ratio,
                                        strike_step=_TURNOVER_STEP)
    st.markdown("---")
    daily_view.render_daily_trend()
    index_check.render_index_check()
    daily_view.render_forecast_section()
    horizon_view.render_horizon_section()
    daily_view.render_path_section()
    tech_overlay.render_overlay_section()

    st.markdown("---")
    st.subheader(t("tech_header"))
    render_timing(hint)

    if not kline.empty:
        tk = enrich_technicals(kline)
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=tk["time_key"], y=tk["close"], name=t("kline_close")))
        if "sma89" in tk.columns:
            fig.add_trace(go.Scatter(x=tk["time_key"], y=tk["sma89"], name="SMA89"))
        apply_plotly_layout_defaults(fig, height=380, title=t("kline_title"))
        st.plotly_chart(fig, use_container_width=True)

    st.markdown("---")
    render_ziwei_crosscheck(ziwei_ctx)
    daily_view.render_observation_uploader()
    daily_view.render_attribute_uploader()
    review_view.render_review_section()
    master_view.render_master_section()

    st.markdown("---")
    # ONE global four-dimension AI read, placed at the very bottom of the page:
    # browse the three boards and technicals first, then generate the read.
    # Full page width, outside the 2:1 tab column layout.
    board_overview = build_tri_board_overview(
        boards=boards,
        processed=processed,
        walls_list=walls_list,
        value_col=flow_value_col,
        buy_ratio=buy_ratio,
        strike_step=_TURNOVER_STEP,
    )
    board_profiles = build_board_profiles(
        boards=boards,
        processed=processed,
        walls_list=walls_list,
        spot=spot,
        value_col=flow_value_col,
        buy_ratio=buy_ratio,
        strike_step=_TURNOVER_STEP,
    )
    cross_month_totals = build_cross_month_totals(
        boards=boards,
        processed=processed,
        buy_ratio=buy_ratio,
        value_col=flow_value_col,
        strike_step=_TURNOVER_STEP,
    )
    global_ctx = build_oic_context(
        board_label=t("ai_global_board"),
        expiry=" / ".join(str(b.strike_time)[:10] for b in boards),
        spot=spot,
        walls=walls_list[0],
        df=processed[0],
        resonance=resonance,
        bull_ratio=bull_ratio,
        buy_ratio=buy_ratio,
        resonance_line=resonance_text(resonance),
        tech_hint=tech_hint,
        flow=build_flow_frame(
            processed[0], buy_ratio, value_col=flow_value_col, strike_step=_TURNOVER_STEP
        ),
        kline=kline,
        value_col=flow_value_col,
        board_overview=board_overview,
        tick_summary=tick_source_summary(processed),
        board_profiles=board_profiles,
        scope="global",
        cross_month_totals=cross_month_totals,
    )
    render_ai_oic_insight(
        global_ctx,
        "global",
        quota_guard=lambda: account_ui.charge("ai_insight"),
        on_consumed=lambda: account_ui.bump("ai_insight"),
    )

    now_hk = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M %Z")
    session = t("session_ok") if hk_session_allows_signal() else t("session_wait")
    source = t("data_source_mock") if use_mock else t("data_source_live")
    st.caption(t("footer", now=now_hk, session=session, source=source))

    # OI snapshots are written by the single-writer capture unit.  Writing the
    # same JSON from every browser session would be a read-modify-write race
    # under concurrent users, so the front end is now strictly read-only.


def _main_body():
    """Four button-style sections; selection survives every widget rerun."""
    gear_col = render_title_and_lang(with_gear=True)
    admin_ui.render_admin_gear(gear_col)
    render_note(t("app_caption"))
    nav = st.session_state.get(_NAV_KEY, "live")
    st.markdown(f"**{t('nav_title')}**")
    st.markdown(_NAV_CSS, unsafe_allow_html=True)
    live_col, sim_col, paper_col, news_col = st.columns([1, 1, 1, 1], gap="small")
    with live_col:
        st.markdown(_nav_marker(nav == "live"), unsafe_allow_html=True)
        if st.button(
            t("tab_live"), key="nav_live", use_container_width=True, type="secondary",
        ):
            st.session_state[_NAV_KEY] = "live"
            st.rerun()
    with sim_col:
        st.markdown(_nav_marker(nav == "sim"), unsafe_allow_html=True)
        if st.button(
            t("tab_backtest"), key="nav_sim", use_container_width=True, type="secondary",
        ):
            st.session_state[_NAV_KEY] = "sim"
            st.rerun()
    with paper_col:
        st.markdown(_nav_marker(nav == "paper"), unsafe_allow_html=True)
        if st.button(
            t("tab_paper"), key="nav_paper", use_container_width=True, type="secondary",
        ):
            st.session_state[_NAV_KEY] = "paper"
            st.rerun()
    with news_col:
        st.markdown(_nav_marker(nav == "news"), unsafe_allow_html=True)
        if st.button(
            t("tab_news"), key="nav_news", use_container_width=True, type="secondary",
        ):
            st.session_state[_NAV_KEY] = "news"
            st.rerun()
    st.caption(t("nav_hint"))
    # The news tab is a standalone public feed: skip the market-data sidebar so
    # opening it never triggers a Futu fetch or OI snapshot work.
    if nav == "news":
        news_ui.render_news_tab()
        return
    # The sidebar is section-independent: theory, connection, r, fetch status
    # and twelve-palace suggestions stay visible on backtest / simulator too.
    side, ziwei_ctx = _render_shared_sidebar()
    if nav == "sim":
        simulator_ui.render_backtest_tab()
    elif nav == "paper":
        paper_ui.render_paper_tab()
    else:
        _render_live_board(side, ziwei_ctx)


if __name__ == "__main__":
    main()