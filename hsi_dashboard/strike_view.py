"""All-contract turnover-by-strike board (the friend's reference view).

The reference tool shows ``HSI OPTIONS TURNOVER BY STRIKE (STEP 200)`` with a
``Group by contract`` selector, a metric selector, a ``2612-18,500`` combined
x-axis and four legend buckets (C Spread / P Spread / C Block / P Block).

This module reproduces that view from OUR data and goes further:

* metric selector: turnover / volume / open interest / premium (flow metrics
  keep the real A/B/X split; stock metrics stay CALL/PUT only),
* group selector: merge all expiries by 200-point strike, or group by contract
  month with a ``YYMM-strike`` combined axis,
* classification selector: the six direction buckets (LC/SC/LP/SP/neutral),
  or the four reference-style trade-type buckets, clearly marked as an
  ESTIMATE from paired call/put activity (HKEX daily reports and Futu quotes
  do not carry an exchange trade-type flag),
* a summary table and a CSV export of exactly what is plotted.

Pure aggregation lives in ``distribution`` / ``distribution_chart`` so the
numbers can be unit-tested without Streamlit.
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .i18n import t
from .turnover_flow import (
    FLOW_CN, FLOW_LC, FLOW_LP, FLOW_PN, FLOW_SC, FLOW_SP,
    classify_weights,
)
from .ui_typography import apply_plotly_layout_defaults

METRICS: Tuple[str, ...] = ("turnover", "volume", "open_interest", "premium")
FLOW_METRICS: Tuple[str, ...] = ("turnover", "volume")
GROUPS: Tuple[str, ...] = ("strike", "contract")
CLASSES: Tuple[str, ...] = ("direction", "trade_type")

DIRECTION_FLOW_BUCKETS: Tuple[str, ...] = (
    FLOW_LC, FLOW_SP, FLOW_CN, FLOW_LP, FLOW_SC, FLOW_PN,
)
DIRECTION_STOCK_BUCKETS: Tuple[str, ...] = ("CALL", "PUT")
TRADE_BUCKETS: Tuple[str, ...] = ("C Spread", "P Spread", "C Block", "P Block")

BUCKET_COLORS: Dict[str, str] = {
    FLOW_LC: "#2f5597", FLOW_SP: "#d64b4b", FLOW_CN: "#9fd6a0",
    FLOW_LP: "#e88ab0", FLOW_SC: "#2fb3a8", FLOW_PN: "#3f8f5f",
    "CALL": "#e74c3c", "PUT": "#27ae60",
    "C Spread": "#7b5cc4", "P Spread": "#d98c3f",
    "C Block": "#2f5597", "P Block": "#d64b4b",
}
# Above / below the zero line, matching turnover_flow's diverging convention.
POSITIVE_FLOWS: Tuple[str, ...] = (FLOW_LC, FLOW_SP, FLOW_CN)
NEGATIVE_FLOWS: Tuple[str, ...] = (FLOW_LP, FLOW_SC, FLOW_PN)

_PAIR_MIN_RATIO = 0.35   # paired call/put activity -> spread/combination estimate


def month_code(strike_time: str) -> str:
    """``2026-12-30`` -> ``2612`` (the reference tool's x-axis prefix)."""
    s = str(strike_time or "")
    return (s[2:4] + s[5:7]) if len(s) >= 7 else ""


def _num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def _metric_values(df: pd.DataFrame, metric: str) -> pd.Series:
    if metric == "premium":
        return _num(df.get("last_price", pd.Series(0.0, index=df.index))) * _num(
            df.get("volume", pd.Series(0.0, index=df.index))
        )
    return _num(df.get(metric, pd.Series(0.0, index=df.index)))


def _labels(metric: str, class_by: str) -> Dict[str, str]:
    out = {"label": t("strike_axis"), "strike": t("chart_strike")}
    for key, i18n_key in (
        (FLOW_LC, "turnover_lc"), (FLOW_SP, "turnover_sp"),
        (FLOW_LP, "turnover_lp"), (FLOW_SC, "turnover_sc"),
        (FLOW_CN, "turnover_cn"), (FLOW_PN, "turnover_pn"),
    ):
        out[key] = t(i18n_key)
    out["CALL"] = t("legend_call_oic")
    out["PUT"] = t("legend_put_oic")
    for key in TRADE_BUCKETS:
        out[key] = t("strike_" + key.lower().replace(" ", "_"))
    return out


def _prepare(processed: Sequence[pd.DataFrame], boards: Sequence[Any],
             metric: str, strike_step: float) -> pd.DataFrame:
    """One row per contract across ALL boards, with month + strike bucket."""
    frames: List[pd.DataFrame] = []
    for i, df in enumerate(processed or []):
        if df is None or df.empty:
            continue
        w = df.copy()
        w["_expiry"] = month_code(
            getattr(boards[i], "strike_time", "") if i < len(boards or []) else ""
        ) or f"M{i + 1}"
        w["_value"] = _metric_values(w, metric)
        w["_bucket"] = (_num(w.get("strike_price", pd.Series(0.0, index=w.index)))
                        // strike_step) * strike_step
        w["_otype"] = w.get("option_type", pd.Series("", index=w.index)).astype(str).str.upper()
        frames.append(w)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True, sort=False)


def _pair_keys(work: pd.DataFrame, group: str) -> set:
    """(expiry, bucket) pairs whose CALL and PUT values look like a spread."""
    if work.empty or "_value" not in work.columns:
        return set()
    g = work.groupby(["_expiry", "_bucket", "_otype"], dropna=False)["_value"].sum().unstack(
        fill_value=0.0
    )
    call = g.get("CALL", pd.Series(0.0, index=g.index))
    put = g.get("PUT", pd.Series(0.0, index=g.index))
    hi = pd.concat([call, put], axis=1).max(axis=1)
    lo = pd.concat([call, put], axis=1).min(axis=1)
    paired = (lo > 0) & (hi > 0) & (lo / hi >= _PAIR_MIN_RATIO)
    if group == "contract":
        return set(paired[paired].index)
    return set((bucket,) for _, bucket in paired[paired].index)


def _trade_bucket(row: pd.Series, paired: set, group: str) -> str:
    """Paired CALL+PUT activity -> Spread estimate; otherwise a one-sided Block."""
    key = (row["_expiry"], row["_bucket"]) if group == "contract" else (row["_bucket"],)
    cp = "C" if row["_otype"] == "CALL" else "P"
    if key in paired:
        return f"{cp} Spread"
    return f"{cp} Block"


def _classified(
    processed: Sequence[pd.DataFrame],
    boards: Sequence[Any],
    *,
    buy_ratio: float = 0.5,
    metric: str = "turnover",
    group: str = "strike",
    class_by: str = "direction",
    strike_step: float = 200.0,
) -> Tuple[pd.DataFrame, Tuple[str, ...]]:
    """One row per contract with the classification bucket columns filled.

    Shared by ``distribution`` (the strike/contract axis) and
    ``monthly_totals`` (the cross-month sum), so the two views are guaranteed
    to add up to exactly the same numbers.
    """
    metric = metric if metric in METRICS else "turnover"
    group = group if group in GROUPS else "strike"
    class_by = class_by if class_by in CLASSES else "direction"
    step = float(strike_step) or 200.0

    if class_by == "trade_type":
        buckets: Tuple[str, ...] = TRADE_BUCKETS
    elif metric in FLOW_METRICS:
        buckets = DIRECTION_FLOW_BUCKETS
    else:
        buckets = DIRECTION_STOCK_BUCKETS

    work = _prepare(processed, boards, metric, step)
    if work.empty:
        return work, buckets

    for b in buckets:
        work[b] = 0.0

    if class_by == "trade_type":
        paired = _pair_keys(work, group)
        for pos, (_, row) in enumerate(work.iterrows()):
            b = _trade_bucket(row, paired, group)
            work.at[pos, b] = float(row["_value"])
    elif metric in FLOW_METRICS:
        value_col = "volume" if metric == "volume" else "turnover"
        # classify_weights reads a_pct/... columns from the row; our own
        # _value column is the metric, so keep the original columns intact.
        for pos, (_, row) in enumerate(work.iterrows()):
            amount = float(row["_value"])
            if amount <= 0:
                continue
            for b, weight in classify_weights(row, buy_ratio, value_col=value_col).items():
                if b in buckets:
                    work.at[pos, b] = amount * weight
    else:
        for pos, (_, row) in enumerate(work.iterrows()):
            b = "CALL" if row["_otype"] == "CALL" else "PUT"
            if b in buckets:
                work.at[pos, b] = float(row["_value"])
    return work, buckets


def distribution(
    processed: Sequence[pd.DataFrame],
    boards: Sequence[Any],
    *,
    buy_ratio: float = 0.5,
    metric: str = "turnover",
    group: str = "strike",
    class_by: str = "direction",
    strike_step: float = 200.0,
) -> pd.DataFrame:
    """Aggregate every monthly board into one distribution frame.

    Columns: ``label`` (x-axis), ``strike``, ``expiry`` and one column per
    classification bucket. Values are in the selected metric's units.
    """
    work, buckets = _classified(processed, boards, buy_ratio=buy_ratio,
                                metric=metric, group=group, class_by=class_by,
                                strike_step=strike_step)
    empty = pd.DataFrame(columns=["label", "strike", "expiry", *buckets])
    if work.empty:
        return empty

    work["strike"] = work["_bucket"]
    work["expiry"] = work["_expiry"]
    if group == "contract":
        work["label"] = work["_expiry"].astype(str) + "-" + work["_bucket"].map(
            lambda v: f"{float(v):,.0f}"
        )
        keys = ["_expiry", "_bucket"]
    else:
        work["label"] = work["_bucket"].map(lambda v: f"{float(v):,.0f}")
        work["expiry"] = ""
        keys = ["_bucket"]

    out = work.groupby(keys, as_index=False)[list(buckets)].sum()
    out = out.rename(columns={"_bucket": "strike", "_expiry": "expiry"})
    if "expiry" not in out.columns:
        out["expiry"] = ""
    out["expiry"] = out["expiry"].astype(str)
    out["label"] = (
        out["expiry"] + "-" + out["strike"].map(lambda v: f"{float(v):,.0f}")
    ) if group == "contract" else out["strike"].map(lambda v: f"{float(v):,.0f}")
    return out[["label", "strike", "expiry", *buckets]].sort_values(
        ["strike", "expiry"]
    ).reset_index(drop=True)


# Sentinel for the "all months added together" row.  Kept as an ASCII token so
# it always sorts after the YYMM month codes and never collides with one.
TOTAL_ROW = "TOTAL"


def monthly_totals(
    processed: Sequence[pd.DataFrame],
    boards: Sequence[Any],
    *,
    buy_ratio: float = 0.5,
    metric: str = "turnover",
    group: str = "strike",
    class_by: str = "direction",
    strike_step: float = 200.0,
) -> pd.DataFrame:
    """Add up every bucket across ALL strikes, per expiry month, plus a total.

    This is the companion view to ``distribution``: instead of showing where
    LC / SP / LP / SC sit on the strike axis, it answers "how much of each is
    there in total, and how much does each month contribute?".
    ``bullish`` / ``bearish`` / ``net`` follow the reference tool's tooltip
    convention: neutral flow is split half up / half down, and the net is
    ``(LC + SP) - (LP + SC)``.
    """
    work, buckets = _classified(processed, boards, buy_ratio=buy_ratio,
                                metric=metric, group=group, class_by=class_by,
                                strike_step=strike_step)
    empty = pd.DataFrame(columns=["expiry", *buckets, "total", "bullish",
                                  "bearish", "net"])
    if work.empty:
        return empty

    out = work.groupby("_expiry", as_index=False)[list(buckets)].sum()
    out = out.rename(columns={"_expiry": "expiry"})
    out["expiry"] = out["expiry"].astype(str)
    total = {"expiry": TOTAL_ROW}
    for b in buckets:
        total[b] = float(out[b].sum())
    out = pd.concat([out, pd.DataFrame([total])], ignore_index=True)
    out = out.sort_values("expiry").reset_index(drop=True)
    out["total"] = out[list(buckets)].sum(axis=1)

    # Only the direction buckets of a flow metric have a bull/bear meaning.
    if class_by == "direction" and metric in FLOW_METRICS:
        neutral = 0.5 * (out.get(FLOW_CN, 0.0) + out.get(FLOW_PN, 0.0))
        out["bullish"] = out.get(FLOW_LC, 0.0) + out.get(FLOW_SP, 0.0) + neutral
        out["bearish"] = out.get(FLOW_LP, 0.0) + out.get(FLOW_SC, 0.0) + neutral
        out["net"] = (out.get(FLOW_LC, 0.0) + out.get(FLOW_SP, 0.0)) - (
            out.get(FLOW_LP, 0.0) + out.get(FLOW_SC, 0.0)
        )
    else:
        out["bullish"] = 0.0
        out["bearish"] = 0.0
        out["net"] = 0.0
    return out[["expiry", *buckets, "total", "bullish", "bearish", "net"]]


def distribution_chart(frame: pd.DataFrame, *, metric: str, class_by: str,
                       group: str, title: str = "", height: int = 440) -> go.Figure:
    """Stacked / diverging bars over the combined strike axis."""
    fig = go.Figure()
    buckets = [c for c in frame.columns if c not in ("label", "strike", "expiry")] if frame is not None else []
    labels = _labels(metric, class_by)
    if frame is not None and not frame.empty:
        x = frame["label"].astype(str).tolist()
        for b in buckets:
            y = pd.to_numeric(frame[b], errors="coerce").fillna(0.0)
            if class_by == "direction" and metric in FLOW_METRICS and b in NEGATIVE_FLOWS:
                y = -y
            fig.add_bar(
                x=x, y=y.tolist(), name=labels.get(b, b),
                marker_color=BUCKET_COLORS.get(b, "#8a94a6"),
                hovertemplate="%{x}<br>" + labels.get(b, b) + ": %{y:,.0f}<extra></extra>",
            )
    mode = "relative" if (class_by == "direction" and metric in FLOW_METRICS) else "stack"
    apply_plotly_layout_defaults(
        fig,
        title=title,
        barmode=mode,
        height=height,
        xaxis_title=labels["label"],
        yaxis_title=t("strike_axis_value_" + metric),
        margin=dict(l=64, r=24, t=64, b=132),
        legend=dict(orientation="h", xref="paper", x=0, xanchor="left",
                    yref="container", y=0.02, yanchor="bottom"),
        hovermode="x unified",
    )
    fig.update_xaxes(tickangle=-45, showgrid=False, type="category")
    fig.update_yaxes(tickformat=",.0f", zeroline=True, zerolinewidth=1,
                     zerolinecolor="#8c8c8c")
    return fig


def _csv(frame: pd.DataFrame) -> str:
    return "\ufeff" + frame.to_csv(index=False)


def _totals_buckets(frame: pd.DataFrame) -> List[str]:
    return [c for c in frame.columns
            if c not in ("expiry", "total", "bullish", "bearish", "net")]


def totals_chart(frame: pd.DataFrame, *, metric: str, class_by: str,
                 title: str = "", height: int = 400) -> go.Figure:
    """Cross-month sum: one bar cluster per month, plus the all-month TOTAL.

    Mirrors ``distribution_chart``'s diverging convention (bullish buckets up,
    bearish buckets down) and overlays the net ``(LC+SP)-(LP+SC)`` line, so a
    single diagram shows both the per-month split and the grand total.
    """
    fig = go.Figure()
    buckets = _totals_buckets(frame)
    labels = _labels(metric, class_by)
    flow = class_by == "direction" and metric in FLOW_METRICS
    total_label = t("strike_total_row")
    x = [total_label if str(e) == TOTAL_ROW else str(e)
         for e in frame["expiry"]] if frame is not None else []
    if frame is not None and not frame.empty:
        for b in buckets:
            y = pd.to_numeric(frame[b], errors="coerce").fillna(0.0)
            if flow and b in NEGATIVE_FLOWS:
                y = -y
            fig.add_bar(
                x=x, y=y.tolist(), name=labels.get(b, b),
                marker_color=BUCKET_COLORS.get(b, "#8a94a6"),
                hovertemplate="%{x}<br>" + labels.get(b, b) + ": %{y:,.0f}<extra></extra>",
            )
        if flow and "net" in frame.columns:
            fig.add_scatter(
                x=x, y=pd.to_numeric(frame["net"], errors="coerce").fillna(0.0).tolist(),
                name=t("strike_net"), mode="lines+markers",
                line=dict(color="#4a4a4a", width=2, dash="dot"),
                marker=dict(size=7, color="#4a4a4a"),
                hovertemplate="%{x}<br>" + t("strike_net") + ": %{y:,.0f}<extra></extra>",
            )
    apply_plotly_layout_defaults(
        fig,
        title=title,
        barmode="relative" if flow else "stack",
        height=height,
        xaxis_title=t("strike_totals_axis"),
        yaxis_title=t("strike_axis_value_" + metric),
        margin=dict(l=64, r=24, t=64, b=88),
        legend=dict(orientation="h", xref="paper", x=0, xanchor="left",
                    yref="container", y=0.02, yanchor="bottom"),
        hovermode="x unified",
    )
    fig.update_xaxes(showgrid=False, type="category")
    fig.update_yaxes(tickformat=",.0f", zeroline=True, zerolinewidth=1,
                     zerolinecolor="#8c8c8c")
    return fig


def _totals_csv(frame: pd.DataFrame) -> str:
    return "\ufeff" + frame.to_csv(index=False)


def render_totals_section(processed: Sequence[pd.DataFrame],
                          boards: Sequence[Any], buy_ratio: float, *,
                          metric: str, group: str, class_by: str,
                          strike_step: float = 200.0) -> None:
    """Companion view: add LC / SP / LP / SC up across all months & strikes."""
    st.markdown("---")
    st.markdown(f"**{t('strike_totals_title')}**")
    frame = monthly_totals(processed, boards, buy_ratio=buy_ratio, metric=metric,
                           group=group, class_by=class_by, strike_step=strike_step)
    if frame.empty:
        st.caption(t("strike_totals_empty"))
        return

    buckets = _totals_buckets(frame)
    labels = _labels(metric, class_by)
    row = frame[frame["expiry"] == TOTAL_ROW].iloc[0]
    grand = float(row["total"]) or 1.0
    flow = class_by == "direction" and metric in FLOW_METRICS

    # The "number series": one total per bucket, exactly what the friend asked
    # for, with the share of the grand total underneath.
    cards = [c for c in (FLOW_LC, FLOW_SP, FLOW_LP, FLOW_SC) if c in buckets] \
        if flow else buckets[:4]
    cols = st.columns(max(1, len(cards)))
    for col, b in zip(cols, cards):
        value = float(row[b])
        with col:
            st.metric(labels.get(b, b), f"{value:,.0f}",
                      f"{value / grand * 100:.1f}% {t('strike_of_total')}")

    if flow:
        bull, bear, net = float(row["bullish"]), float(row["bearish"]), float(row["net"])
        c1, c2, c3 = st.columns(3)
        c1.metric(t("strike_bullish_total"), f"{bull:,.0f}",
                  f"{bull / grand * 100:.1f}% {t('strike_of_total')}")
        c2.metric(t("strike_bearish_total"), f"{bear:,.0f}",
                  f"{bear / grand * 100:.1f}% {t('strike_of_total')}")
        c3.metric(t("strike_net"), f"{net:+,.0f}")

    st.plotly_chart(totals_chart(frame, metric=metric, class_by=class_by,
                                 title=t("strike_totals_chart_title",
                                         metric=t("strike_metric_" + metric))),
                    use_container_width=True)
    st.caption(t("strike_totals_caption"))
    if not flow:
        st.caption(t("strike_totals_nonflow_note"))

    shown = frame.copy()
    shown["expiry"] = shown["expiry"].map(
        lambda v: t("strike_total_row") if str(v) == TOTAL_ROW else str(v)
    )
    rename = {"expiry": t("strike_totals_month"), "total": t("strike_grand_total"),
              **labels}
    if flow:
        rename.update(bullish=t("strike_bullish_total"),
                      bearish=t("strike_bearish_total"), net=t("strike_net"))
    else:
        shown = shown.drop(columns=["bullish", "bearish", "net"])
    st.dataframe(shown.rename(columns=rename), use_container_width=True, height=260)
    st.download_button(t("strike_totals_csv"), data=_totals_csv(frame),
                       file_name=f"hsi_totals_{metric}_{group}_{class_by}.csv",
                       mime="text/csv")


def render_all_contract_view(processed: Sequence[pd.DataFrame], boards: Sequence[Any],
                             buy_ratio: float, *, strike_step: float = 200.0) -> None:
    """Public section: metric / group / classification selectors + chart + CSV."""
    st.markdown(f"**{t('strike_title')}**")
    c1, c2, c3 = st.columns(3)
    metric_labels = {t("strike_metric_" + m): m for m in METRICS}
    group_labels = {t("strike_group_" + g): g for g in GROUPS}
    class_labels = {t("strike_class_" + c): c for c in CLASSES}
    with c1:
        metric = metric_labels[st.selectbox(t("strike_metric"), list(metric_labels),
                                            key="strike_view_metric")]
    with c2:
        group = group_labels[st.selectbox(t("strike_group"), list(group_labels),
                                          key="strike_view_group")]
    with c3:
        class_by = class_labels[st.selectbox(t("strike_class"), list(class_labels),
                                             key="strike_view_class")]

    frame = distribution(processed, boards, buy_ratio=buy_ratio, metric=metric,
                         group=group, class_by=class_by, strike_step=strike_step)
    if frame.empty:
        st.caption(t("strike_empty"))
        return
    title = t("strike_chart_title", metric=t("strike_metric_" + metric),
              group=t("strike_group_" + group), step=int(strike_step))
    st.plotly_chart(distribution_chart(frame, metric=metric, class_by=class_by,
                                       group=group, title=title),
                    use_container_width=True)
    st.caption(t("strike_caption"))
    if class_by == "trade_type":
        st.caption(t("strike_trade_note"))
    elif metric not in FLOW_METRICS:
        st.caption(t("strike_stock_note"))

    labels = _labels(metric, class_by)
    shown = frame.drop(columns=["expiry"] if group == "strike" else []).rename(
        columns={"label": labels["label"], "strike": labels["strike"], **labels}
    )
    st.dataframe(shown, use_container_width=True, height=280)
    st.download_button(t("strike_csv"), data=_csv(frame),
                       file_name=f"hsi_strike_{metric}_{group}_{class_by}.csv", mime="text/csv")

    render_totals_section(processed, boards, buy_ratio, metric=metric,
                          group=group, class_by=class_by, strike_step=strike_step)
